"""Train and chronologically evaluate a research-only advanced match winner model.

The current production artifacts are loaded only as a frozen baseline. This script
never overwrites them and never changes production inference.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from catboost import CatBoostClassifier
from lightgbm import LGBMClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, brier_score_loss, log_loss, roc_auc_score
from sklearn.preprocessing import OrdinalEncoder

from scripts.cricsheet_features import build_chronological_training_rows


ROOT = Path(__file__).resolve().parents[1]
CATEGORICAL_FEATURES = (
    "format", "gender", "competition", "venue", "team1", "team2", "toss_decision",
)
METADATA_COLUMNS = {"match_id", "match_date", "target_team1_win"}
BASELINE_CATEGORICAL = ("match_type", "team1", "team2", "venue", "toss_decision")


def _feature_names(model):
    for attribute in ("feature_names_", "feature_name_"):
        value = getattr(model, attribute, None)
        if value is not None and len(value):
            return list(value)
    method = getattr(model, "feature_name", None)
    if callable(method):
        value = method()
        if value:
            return list(value)
    raise RuntimeError("Baseline model does not expose its trained feature names")


def _baseline_frame(rows, mappings):
    values = []
    for row in rows:
        toss_winner = row.get("toss_winner_team1")
        values.append({
            "match_type": "ODI" if row["format"] == "ODI" else "T20",
            "team1": row.get("team1") or "__UNKNOWN__",
            "team2": row.get("team2") or "__UNKNOWN__",
            "venue": row.get("venue") or "__UNKNOWN__",
            "toss_decision": row.get("toss_decision") or "unknown",
            "team1_elo": row.get("team1_elo") if row.get("team1_elo") is not None else 1500.0,
            "team2_elo": row.get("team2_elo") if row.get("team2_elo") is not None else 1500.0,
            "toss_win_team1": int(toss_winner) if toss_winner is not None else 0,
            "team1_form": row.get("team1_win_rate_5") if row.get("team1_win_rate_5") is not None else 0.5,
            "team2_form": row.get("team2_win_rate_5") if row.get("team2_win_rate_5") is not None else 0.5,
            "h2h_team1_ratio": row.get("h2h_team1_win_rate_10") if row.get("h2h_team1_win_rate_10") is not None else 0.5,
            "venue_form_t1": row.get("venue_team1_win_rate_10") if row.get("venue_team1_win_rate_10") is not None else 0.5,
            "venue_form_t2": row.get("venue_team2_win_rate_10") if row.get("venue_team2_win_rate_10") is not None else 0.5,
        })
    frame = pd.DataFrame(values)
    for column in BASELINE_CATEGORICAL:
        categories = [str(item) for item in mappings.get(column, [])]
        if "__UNKNOWN__" not in categories:
            categories.append("__UNKNOWN__")
        known = set(categories)
        normalized = [str(value) if str(value) in known else "__UNKNOWN__" for value in frame[column]]
        frame[column] = pd.Categorical(normalized, categories=categories)
    return frame


def _class_one_probability(model, frame):
    probabilities = np.asarray(model.predict_proba(frame), dtype=float)
    classes = list(model.classes_)
    if 1 not in classes:
        raise RuntimeError(f"Baseline model has no class 1: {classes}")
    return probabilities[:, classes.index(1)]


def _logit(probabilities):
    p = np.clip(np.asarray(probabilities, dtype=float), 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p)).reshape(-1, 1)


def _fit_calibrator(probabilities, labels):
    if len(set(int(value) for value in labels)) < 2:
        return None
    calibrator = LogisticRegression(C=1e6, solver="lbfgs", random_state=42)
    calibrator.fit(_logit(probabilities), labels)
    return calibrator


def _apply_calibrator(calibrator, probabilities):
    if calibrator is None:
        return np.asarray(probabilities, dtype=float)
    return calibrator.predict_proba(_logit(probabilities))[:, 1]


def _metrics(labels, probabilities):
    labels = np.asarray(labels, dtype=int)
    probabilities = np.clip(np.asarray(probabilities, dtype=float), 1e-6, 1 - 1e-6)
    result = {
        "matches": int(len(labels)),
        "log_loss": float(log_loss(labels, probabilities, labels=[0, 1])),
        "brier_score": float(brier_score_loss(labels, probabilities)),
        "accuracy": float(accuracy_score(labels, probabilities >= 0.5)),
    }
    result["roc_auc"] = (
        float(roc_auc_score(labels, probabilities))
        if len(set(labels.tolist())) == 2 else None
    )
    return result


def _prepare_candidate_frames(frame, feature_columns, categorical_columns, encoder=None, fit=False):
    x = frame.loc[:, feature_columns].copy()
    for column in categorical_columns:
        x[column] = x[column].fillna("__UNKNOWN__").astype(str)
    numeric_columns = [column for column in feature_columns if column not in categorical_columns]
    for column in numeric_columns:
        x[column] = pd.to_numeric(x[column], errors="coerce").astype(float)

    catboost_frame = x.copy()
    lgb_frame = x.copy()
    if fit:
        encoder = OrdinalEncoder(
            handle_unknown="use_encoded_value", unknown_value=-1, dtype=np.int32
        )
        lgb_frame.loc[:, list(categorical_columns)] = encoder.fit_transform(
            lgb_frame.loc[:, list(categorical_columns)]
        )
    else:
        lgb_frame.loc[:, list(categorical_columns)] = encoder.transform(
            lgb_frame.loc[:, list(categorical_columns)]
        )
    for column in categorical_columns:
        lgb_frame[column] = lgb_frame[column].astype(np.int32)
    return catboost_frame, lgb_frame, encoder


def train_and_evaluate(matches, output_path, report_path):
    rows = build_chronological_training_rows(matches)
    if len(rows) < 1000:
        raise RuntimeError(f"Insufficient in-scope completed matches for training: {len(rows)}")
    frame = pd.DataFrame(rows)
    frame["match_date"] = pd.to_datetime(frame["match_date"], errors="coerce")
    frame = frame.dropna(subset=["match_date", "target_team1_win"]).sort_values("match_date", kind="mergesort").reset_index(drop=True)
    frame["target_team1_win"] = frame["target_team1_win"].astype(int)

    train_mask = frame["match_date"] < pd.Timestamp("2024-01-01")
    calibration_mask = (
        (frame["match_date"] >= pd.Timestamp("2024-01-01"))
        & (frame["match_date"] < pd.Timestamp("2025-01-01"))
    )
    test_mask = frame["match_date"] >= pd.Timestamp("2025-01-01")
    if min(int(train_mask.sum()), int(calibration_mask.sum()), int(test_mask.sum())) < 100:
        raise RuntimeError(
            "Chronological split is too small: "
            f"train={int(train_mask.sum())}, calibration={int(calibration_mask.sum())}, "
            f"test={int(test_mask.sum())}"
        )

    feature_columns = [
        column for column in frame.columns if column not in METADATA_COLUMNS
    ]
    categorical_columns = [column for column in CATEGORICAL_FEATURES if column in feature_columns]
    y = frame["target_team1_win"].to_numpy()
    train_idx = frame.index[train_mask]
    calibration_idx = frame.index[calibration_mask]
    test_idx = frame.index[test_mask]
    _, _, encoder = _prepare_candidate_frames(
        frame.loc[train_idx], feature_columns, categorical_columns, fit=True
    )
    x_cat, x_lgb, _ = _prepare_candidate_frames(
        frame, feature_columns, categorical_columns, encoder=encoder, fit=False
    )

    cat_indices = [feature_columns.index(column) for column in categorical_columns]
    cat_model = CatBoostClassifier(
        iterations=450, depth=6, learning_rate=0.04, loss_function="Logloss",
        eval_metric="Logloss", l2_leaf_reg=4, random_seed=42,
        verbose=False, allow_writing_files=False,
    )
    cat_model.fit(
        x_cat.loc[train_idx], y[frame.index.get_indexer(train_idx)],
        cat_features=cat_indices,
    )

    lgb_model = LGBMClassifier(
        n_estimators=450, learning_rate=0.035, num_leaves=31,
        max_depth=-1, subsample=0.85, colsample_bytree=0.85,
        reg_lambda=2.0, random_state=42, verbosity=-1,
    )
    lgb_model.fit(
        x_lgb.loc[train_idx], y[frame.index.get_indexer(train_idx)],
        categorical_feature=cat_indices,
    )

    def candidate_probability(indices):
        p_cat = _class_one_probability(cat_model, x_cat.loc[indices])
        p_lgb = _class_one_probability(lgb_model, x_lgb.loc[indices])
        return (p_cat + p_lgb) / 2.0

    candidate_cal_raw = candidate_probability(calibration_idx)
    candidate_test_raw = candidate_probability(test_idx)
    candidate_calibrator = _fit_calibrator(
        candidate_cal_raw, frame.loc[calibration_idx, "target_team1_win"].to_numpy()
    )
    candidate_test_calibrated = _apply_calibrator(candidate_calibrator, candidate_test_raw)

    baseline_models = joblib.load(ROOT / "cricket_ensemble_modern.joblib")
    mappings = joblib.load(ROOT / "category_mappings.joblib")
    baseline_features = _baseline_frame(frame.to_dict("records"), mappings)
    baseline_cal_frame = baseline_features.iloc[calibration_idx].reset_index(drop=True)
    baseline_test_frame = baseline_features.iloc[test_idx].reset_index(drop=True)

    def baseline_probability(subset):
        p_cat = _class_one_probability(
            baseline_models["cat"], subset.loc[:, _feature_names(baseline_models["cat"])]
        )
        p_lgb = _class_one_probability(
            baseline_models["lgb"], subset.loc[:, _feature_names(baseline_models["lgb"])]
        )
        return (p_cat + p_lgb) / 2.0

    baseline_cal_raw = baseline_probability(baseline_cal_frame)
    baseline_test_raw = baseline_probability(baseline_test_frame)
    baseline_calibrator = _fit_calibrator(
        baseline_cal_raw, frame.loc[calibration_idx, "target_team1_win"].to_numpy()
    )
    baseline_test_calibrated = _apply_calibrator(baseline_calibrator, baseline_test_raw)
    labels = frame.loc[test_idx, "target_team1_win"].to_numpy()

    baseline_metrics = _metrics(labels, baseline_test_calibrated)
    candidate_metrics = _metrics(labels, candidate_test_calibrated)
    improved = (
        candidate_metrics["log_loss"] < baseline_metrics["log_loss"]
        and candidate_metrics["brier_score"] < baseline_metrics["brier_score"]
        and candidate_metrics["accuracy"] >= baseline_metrics["accuracy"] - 0.02
    )
    report = {
        "scope": "International ODI, International T20, and Cricsheet-covered existing T20 leagues only",
        "split": {
            "train_before": "2024-01-01",
            "calibration": "2024-01-01 through 2024-12-31",
            "test_from": "2025-01-01",
            "train_matches": int(train_mask.sum()),
            "calibration_matches": int(calibration_mask.sum()),
            "test_matches": int(test_mask.sum()),
            "first_test_date": str(frame.loc[test_idx, "match_date"].min().date()),
            "last_test_date": str(frame.loc[test_idx, "match_date"].max().date()),
        },
        "baseline_calibrated": baseline_metrics,
        "candidate_calibrated": candidate_metrics,
        "candidate_improved": bool(improved),
        "feature_count": len(feature_columns),
        "features": feature_columns,
        "categorical_features": categorical_columns,
        "notes": [
            "All features are computed from strictly earlier match dates; same-day outcomes are applied only after same-day feature rows are built.",
            "Both baseline and candidate are calibrated on the same chronological calibration period.",
            "The frozen production estimators are evaluated on a reconstructed as-of feature frame from the same historical cohort; this is a controlled model comparison, not a claim that every historical provider snapshot is exactly reproducible.",
            "This is an offline research artifact only; it is not connected to production inference.",
        ],
    }

    artifact = {
        "model_type": "advanced_cricsheet_ensemble_candidate",
        "cat": cat_model,
        "lgb": lgb_model,
        "lgb_encoder": encoder,
        "calibrator": candidate_calibrator,
        "feature_columns": feature_columns,
        "categorical_columns": categorical_columns,
        "metrics": report,
        "source": "Cricsheet ODC-BY 1.0",
    }
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    Path(report_path).parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(artifact, output_path)
    Path(report_path).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("ADVANCED_MODEL_BASELINE=" + json.dumps(baseline_metrics, sort_keys=True))
    print("ADVANCED_MODEL_CANDIDATE=" + json.dumps(candidate_metrics, sort_keys=True))
    print("ADVANCED_MODEL_CANDIDATE_IMPROVED=" + str(bool(improved)).upper())
    print("ADVANCED_MODEL_FEATURE_COUNT=" + str(len(feature_columns)))
    print("ADVANCED_MODEL_REPORT=" + str(report_path))
    print("ADVANCED_MODEL_ARTIFACT=" + str(output_path))
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", default="/tmp/advanced_model_candidate.joblib")
    parser.add_argument("--report", default="/tmp/advanced_model_report.json")
    args = parser.parse_args()
    matches = json.loads(Path(args.input).read_text(encoding="utf-8"))
    train_and_evaluate(matches, args.output, args.report)


if __name__ == "__main__":
    main()
