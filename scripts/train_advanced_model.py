"""Train and chronologically evaluate a research-only advanced match winner model.

The comparison baseline is retrained with the current production 11-feature schema
on the same historical cohort and chronological split. This avoids evaluating
production artifacts on dates that may already have appeared in their unknown
training set. No production artifact is overwritten.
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

try:
    from scripts.cricsheet_features import build_chronological_training_rows
except ModuleNotFoundError as exc:
    if exc.name != "scripts":
        raise
    from cricsheet_features import build_chronological_training_rows


ROOT = Path(__file__).resolve().parents[1]
CATEGORICAL_FEATURES = (
    "format", "gender", "competition", "venue", "team1", "team2", "toss_decision",
)
BASELINE_CATEGORICAL = ("match_type", "team1", "team2", "venue", "toss_decision")
METADATA_COLUMNS = {"match_id", "match_date", "target_team1_win"}


def _baseline_frame(rows):
    """Rebuild the production model's 11-feature schema from the same as-of rows."""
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
        })
    return pd.DataFrame(values)


def _class_one_probability(model, frame):
    probabilities = np.asarray(model.predict_proba(frame), dtype=float)
    classes = list(model.classes_)
    if 1 not in classes:
        raise RuntimeError(f"Model has no class 1: {classes}")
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


def _prepare_frames(frame, feature_columns, categorical_columns, encoder=None, fit=False):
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
        encoded = encoder.fit_transform(lgb_frame.loc[:, list(categorical_columns)])
    else:
        encoded = encoder.transform(lgb_frame.loc[:, list(categorical_columns)])
    for index, column in enumerate(categorical_columns):
        lgb_frame[column] = encoded[:, index].astype(np.int32)
    return catboost_frame, lgb_frame, encoder


def _train_ensemble(frame, feature_columns, categorical_columns, train_indices, labels, iterations=450, depth=6, learning_rate=0.04, num_leaves=31):
    _, _, encoder = _prepare_frames(
        frame.loc[train_indices], feature_columns, categorical_columns, fit=True
    )
    x_cat, x_lgb, _ = _prepare_frames(
        frame, feature_columns, categorical_columns, encoder=encoder, fit=False
    )
    cat_indices = [feature_columns.index(column) for column in categorical_columns]
    y_train = labels[train_indices]

    cat_model = CatBoostClassifier(
        iterations=iterations, depth=depth, learning_rate=learning_rate, loss_function="Logloss",
        eval_metric="Logloss", l2_leaf_reg=4, random_seed=42,
        verbose=False, allow_writing_files=False,
    )
    cat_model.fit(x_cat.loc[train_indices], y_train, cat_features=cat_indices)

    lgb_model = LGBMClassifier(
        n_estimators=iterations, learning_rate=learning_rate * 0.875, num_leaves=num_leaves,
        max_depth=-1, subsample=0.85, colsample_bytree=0.85,
        reg_lambda=2.0, random_state=42, verbosity=-1,
    )
    lgb_model.fit(
        x_lgb.loc[train_indices], y_train, categorical_feature=cat_indices
    )

    def predict(indices):
        p_cat = _class_one_probability(cat_model, x_cat.loc[indices])
        p_lgb = _class_one_probability(lgb_model, x_lgb.loc[indices])
        return (p_cat + p_lgb) / 2.0

    return {
        "cat": cat_model,
        "lgb": lgb_model,
        "encoder": encoder,
        "feature_columns": list(feature_columns),
        "categorical_columns": list(categorical_columns),
        "predict": predict,
    }


def train_and_evaluate(matches, output_path, report_path):
    rows = build_chronological_training_rows(matches)
    if len(rows) < 1000:
        raise RuntimeError(f"Insufficient in-scope completed matches for training: {len(rows)}")
    frame = pd.DataFrame(rows)
    frame["match_date"] = pd.to_datetime(frame["match_date"], errors="coerce")
    frame = (
        frame.dropna(subset=["match_date", "target_team1_win"])
        .sort_values("match_date", kind="mergesort")
        .reset_index(drop=True)
    )
    frame["target_team1_win"] = frame["target_team1_win"].astype(int)

    train_mask = frame["match_date"] < pd.Timestamp("2024-01-01")
    calibration_mask = (
        (frame["match_date"] >= pd.Timestamp("2024-01-01"))
        & (frame["match_date"] < pd.Timestamp("2025-01-01"))
    )
    test_mask = frame["match_date"] >= pd.Timestamp("2025-01-01")
    split_sizes = (
        int(train_mask.sum()), int(calibration_mask.sum()), int(test_mask.sum())
    )
    if min(split_sizes) < 100:
        raise RuntimeError(
            "Chronological split is too small: "
            f"train={split_sizes[0]}, calibration={split_sizes[1]}, test={split_sizes[2]}"
        )

    train_indices = np.flatnonzero(train_mask.to_numpy())
    calibration_indices = np.flatnonzero(calibration_mask.to_numpy())
    test_indices = np.flatnonzero(test_mask.to_numpy())
    labels = frame["target_team1_win"].to_numpy(dtype=int)

    advanced_features = [
        column for column in frame.columns if column not in METADATA_COLUMNS
    ]
    advanced_categorical = [
        column for column in CATEGORICAL_FEATURES if column in advanced_features
    ]
    advanced_ensemble = _train_ensemble(
        frame, advanced_features, advanced_categorical, train_indices, labels
    )

    baseline_frame = _baseline_frame(frame.to_dict("records"))
    baseline_features = list(baseline_frame.columns)
    baseline_ensemble = _train_ensemble(
        baseline_frame, baseline_features, list(BASELINE_CATEGORICAL),
        train_indices, labels,
    )

    baseline_cal_raw = baseline_ensemble["predict"](calibration_indices)
    baseline_test_raw = baseline_ensemble["predict"](test_indices)
    baseline_calibrator = _fit_calibrator(
        baseline_cal_raw, labels[calibration_indices]
    )
    baseline_test_calibrated = _apply_calibrator(
        baseline_calibrator, baseline_test_raw
    )

    candidate_cal_raw = advanced_ensemble["predict"](calibration_indices)
    candidate_test_raw = advanced_ensemble["predict"](test_indices)
    candidate_calibrator = _fit_calibrator(
        candidate_cal_raw, labels[calibration_indices]
    )
    candidate_test_calibrated = _apply_calibrator(
        candidate_calibrator, candidate_test_raw
    )

    baseline_metrics = _metrics(labels[test_indices], baseline_test_calibrated)
    candidate_metrics = _metrics(labels[test_indices], candidate_test_calibrated)

    test_metadata = frame.iloc[test_indices].reset_index(drop=True)
    test_labels = labels[test_indices]

    def segment_report(column, minimum_matches=50, base_mask=None):
        segments = {}
        regressions = []
        values = test_metadata[column].fillna("__UNKNOWN__").astype(str)
        for value in sorted(values.unique()):
            mask = values.eq(value).to_numpy()
            if base_mask is not None:
                mask = mask & base_mask
            if int(mask.sum()) < minimum_matches:
                continue
            baseline_segment = _metrics(test_labels[mask], baseline_test_calibrated[mask])
            candidate_segment = _metrics(test_labels[mask], candidate_test_calibrated[mask])
            segments[value] = {
                "baseline": baseline_segment,
                "candidate": candidate_segment,
            }
            if (
                candidate_segment["log_loss"] > baseline_segment["log_loss"] + 0.02
                or candidate_segment["brier_score"] > baseline_segment["brier_score"] + 0.01
            ):
                regressions.append(value)
        return segments, regressions

    format_metrics, format_regressions = segment_report("format", minimum_matches=50)
    gender_metrics = {}
    gender_regressions = {}
    for fmt in sorted(test_metadata["format"].astype(str).unique()):
        format_mask = test_metadata["format"].astype(str).eq(fmt).to_numpy()
        gender_metrics[fmt], gender_regressions[fmt] = segment_report(
            "gender", minimum_matches=100, base_mask=format_mask
        )
    t20_league_mask = test_metadata["format"].astype(str).eq("T20_LEAGUE").to_numpy()
    competition_metrics, competition_regressions = segment_report(
        "competition", minimum_matches=50, base_mask=t20_league_mask
    )

    def is_segment_better(segment):
        baseline_segment = segment["baseline"]
        candidate_segment = segment["candidate"]
        return (
            candidate_segment["log_loss"] < baseline_segment["log_loss"]
            and candidate_segment["brier_score"] < baseline_segment["brier_score"]
            and candidate_segment["accuracy"] >= baseline_segment["accuracy"] - 0.02
        )

    # ODI has a smaller history pool than T20. Train a separately regularized
    # specialist with a compact cricket-specific feature set before routing it.
    odi_frame = frame[frame["format"].astype(str) == "ODI"].reset_index(drop=True)
    odi_train_mask = odi_frame["match_date"] < pd.Timestamp("2024-01-01")
    odi_cal_mask = (
        (odi_frame["match_date"] >= pd.Timestamp("2024-01-01"))
        & (odi_frame["match_date"] < pd.Timestamp("2025-01-01"))
    )
    odi_test_mask = odi_frame["match_date"] >= pd.Timestamp("2025-01-01")
    odi_split_sizes = (
        int(odi_train_mask.sum()), int(odi_cal_mask.sum()), int(odi_test_mask.sum())
    )
    odi_specialist = None
    odi_specialist_report = {"available": False, "reason": "insufficient ODI chronological split"}
    if min(odi_split_sizes) >= 100:
        odi_train_indices = np.flatnonzero(odi_train_mask.to_numpy())
        odi_cal_indices = np.flatnonzero(odi_cal_mask.to_numpy())
        odi_test_indices = np.flatnonzero(odi_test_mask.to_numpy())
        odi_labels = odi_frame["target_team1_win"].to_numpy(dtype=int)

        odi_base_features = [
            "gender", "venue", "team1", "team2", "toss_winner_team1", "toss_decision",
            "team1_elo", "team2_elo", "h2h_team1_win_rate_10",
            "venue_first_innings_runs_avg_10", "venue_bat_first_win_rate_10",
            "venue_team1_win_rate_10", "venue_team2_win_rate_10",
        ]
        odi_team_suffixes = [
            "win_rate_5", "win_rate_10", "runs_10", "wickets_lost_10", "run_rate_10",
            "bowling_economy_10", "bowling_wickets_10", "bowling_dot_rate_10",
            "powerplay_run_rate_10", "middle_run_rate_10", "death_run_rate_10",
            "powerplay_wickets_10", "death_wickets_10",
            "player_batting_strike_rate_10", "player_top_batter_runs_10",
            "player_top_bowler_wickets_10", "player_top_bowler_economy_10",
            "partnership_runs_avg_10", "partnership_top_runs_10",
            "partnership_run_rate_avg_10", "bowling_extras_per_6_10",
            "bowling_wides_per_6_10", "bowling_no_balls_per_6_10",
            "chase_win_rate_10", "bat_first_win_rate_10",
            "days_since_last_match", "matches_last_7_days", "matches_last_30_days",
        ]
        odi_features = [name for name in odi_base_features if name in odi_frame.columns]
        for side in ("team1", "team2"):
            odi_features.extend(
                f"{side}_{suffix}" for suffix in odi_team_suffixes
                if f"{side}_{suffix}" in odi_frame.columns
            )
        odi_features = list(dict.fromkeys(odi_features))
        odi_categorical = [
            name for name in ("gender", "venue", "team1", "team2", "toss_decision")
            if name in odi_features
        ]
        odi_candidate_ensemble = _train_ensemble(
            odi_frame, odi_features, odi_categorical, odi_train_indices, odi_labels,
            iterations=300, depth=4, learning_rate=0.03, num_leaves=15,
        )
        odi_baseline_frame = _baseline_frame(odi_frame.to_dict("records"))
        odi_baseline_ensemble = _train_ensemble(
            odi_baseline_frame, list(odi_baseline_frame.columns),
            list(BASELINE_CATEGORICAL), odi_train_indices, odi_labels,
            iterations=300, depth=4, learning_rate=0.03, num_leaves=15,
        )
        odi_base_cal_raw = odi_baseline_ensemble["predict"](odi_cal_indices)
        odi_base_test_raw = odi_baseline_ensemble["predict"](odi_test_indices)
        odi_base_calibrator = _fit_calibrator(
            odi_base_cal_raw, odi_labels[odi_cal_indices]
        )
        odi_base_test_cal = _apply_calibrator(odi_base_calibrator, odi_base_test_raw)
        odi_candidate_cal_raw = odi_candidate_ensemble["predict"](odi_cal_indices)
        odi_candidate_test_raw = odi_candidate_ensemble["predict"](odi_test_indices)
        odi_candidate_calibrator = _fit_calibrator(
            odi_candidate_cal_raw, odi_labels[odi_cal_indices]
        )
        odi_candidate_test_cal = _apply_calibrator(
            odi_candidate_calibrator, odi_candidate_test_raw
        )
        odi_base_metrics = _metrics(odi_labels[odi_test_indices], odi_base_test_cal)
        odi_candidate_metrics = _metrics(odi_labels[odi_test_indices], odi_candidate_test_cal)
        odi_test_meta = odi_frame.iloc[odi_test_indices].reset_index(drop=True)
        odi_gender_metrics = {}
        odi_gender_routes = {}
        for gender in sorted(odi_test_meta["gender"].astype(str).unique()):
            mask = odi_test_meta["gender"].astype(str).eq(gender).to_numpy()
            if int(mask.sum()) < 100:
                continue
            segment = {
                "baseline": _metrics(odi_labels[odi_test_indices][mask], odi_base_test_cal[mask]),
                "candidate": _metrics(odi_labels[odi_test_indices][mask], odi_candidate_test_cal[mask]),
            }
            odi_gender_metrics[gender] = segment
            odi_gender_routes[gender] = (
                "advanced_candidate" if is_segment_better(segment) else "current_production"
            )
        odi_specialist = {
            "cat": odi_candidate_ensemble["cat"],
            "lgb": odi_candidate_ensemble["lgb"],
            "encoder": odi_candidate_ensemble["encoder"],
            "calibrator": odi_candidate_calibrator,
            "feature_columns": odi_features,
            "categorical_columns": odi_categorical,
        }
        odi_specialist_report = {
            "available": True,
            "split": {
                "train_matches": odi_split_sizes[0],
                "calibration_matches": odi_split_sizes[1],
                "test_matches": odi_split_sizes[2],
            },
            "baseline": odi_base_metrics,
            "candidate": odi_candidate_metrics,
            "candidate_improved": is_segment_better({"baseline": odi_base_metrics, "candidate": odi_candidate_metrics}),
            "gender_metrics": odi_gender_metrics,
            "gender_routes": odi_gender_routes,
            "feature_count": len(odi_features),
            "features": odi_features,
        }

    scope = json.loads((ROOT / "data" / "model_scope.json").read_text(encoding="utf-8"))
    all_t20_competitions = set(scope["existing_t20_leagues"])
    all_t20_competitions.update(
        scope.get("observed_current_t20_competitions_without_verified_cricsheet_archive", [])
    )
    selected_routes = {
        "ODI": {"default": "current_production", "gender_overrides": {}},
        "T20I": {"default": "current_production", "gender_overrides": {}},
        "T20_LEAGUE": {
            "default": "current_production",
            "competition_overrides": {
                competition: "current_production"
                for competition in sorted(all_t20_competitions)
            },
        },
    }
    for fmt in ("ODI", "T20I"):
        for gender, segment in gender_metrics.get(fmt, {}).items():
            if is_segment_better(segment):
                selected_routes[fmt]["gender_overrides"][gender] = "advanced_candidate"
    for competition, segment in competition_metrics.items():
        if is_segment_better(segment):
            selected_routes["T20_LEAGUE"]["competition_overrides"][competition] = "advanced_candidate"
    if odi_specialist_report.get("available"):
        for gender, model_name in odi_specialist_report.get("gender_routes", {}).items():
            if model_name in {"advanced_candidate", "odi_specialist_candidate"}:
                selected_routes["ODI"]["gender_overrides"][gender] = "odi_specialist_candidate"

    advanced_routes = []
    for fmt, route in selected_routes.items():
        advanced_routes.extend(
            f"{fmt}:gender:{gender}"
            for gender, model_name in route.get("gender_overrides", {}).items()
            if model_name == "advanced_candidate"
        )
        advanced_routes.extend(
            f"{fmt}:competition:{competition}"
            for competition, model_name in route.get("competition_overrides", {}).items()
            if model_name == "advanced_candidate"
        )
    improved = (
        candidate_metrics["log_loss"] < baseline_metrics["log_loss"]
        and candidate_metrics["brier_score"] < baseline_metrics["brier_score"]
        and candidate_metrics["accuracy"] >= baseline_metrics["accuracy"] - 0.02
    )
    report = {
        "scope": "International ODI, International T20, and Cricsheet-covered existing T20 leagues only",
        "data_attribution": "Cricsheet (https://cricsheet.org/), data licensed under the Open Data Commons Attribution License 1.0 (ODC-BY 1.0).",
        "comparison": "Retrained current 11-feature CatBoost/LightGBM baseline vs advanced-feature CatBoost/LightGBM ensemble on identical chronological data splits.",
        "split": {
            "train_before": "2024-01-01",
            "calibration": "2024-01-01 through 2024-12-31",
            "test_from": "2025-01-01",
            "train_matches": split_sizes[0],
            "calibration_matches": split_sizes[1],
            "test_matches": split_sizes[2],
            "first_test_date": str(frame.loc[test_indices, "match_date"].min().date()),
            "last_test_date": str(frame.loc[test_indices, "match_date"].max().date()),
        },
        "baseline_calibrated": baseline_metrics,
        "candidate_calibrated": candidate_metrics,
        "odi_specialist": odi_specialist_report,
        "format_metrics": format_metrics,
        "gender_metrics": gender_metrics,
        "competition_metrics": competition_metrics,
        "format_regressions": format_regressions,
        "gender_regressions": gender_regressions,
        "competition_regressions": competition_regressions,
        "selected_routes": selected_routes,
        "advanced_routes_validated": advanced_routes,
        "segment_minimum_matches": {"format": 50, "gender": 100, "competition": 50},
        "candidate_improved": bool(improved),
        "promotion_ready": False,
        "baseline_feature_count": len(baseline_features),
        "candidate_feature_count": len(advanced_features),
        "candidate_features": advanced_features,
        "categorical_features": advanced_categorical,
        "notes": [
            "All features use strictly earlier match dates; same-day outcomes are applied only after same-day feature rows are built.",
            "Both models use the same train, calibration, and final test matches and are calibrated on the same 2024 period.",
            "The original production model artifacts were not used for test metrics because their historical training cutoff is not documented in the repository; the 11-feature baseline is retrained on the same chronological split to prevent test leakage.",
            "This is an offline research artifact only; it is not connected to production inference.",
            "For T20 leagues, a competition-specific route takes precedence over any broader format or gender route; unvalidated and uncovered existing competitions remain on the current production model.",
        ],
    }

    artifact = {
        "model_type": "advanced_cricsheet_ensemble_candidate",
        "cat": advanced_ensemble["cat"],
        "lgb": advanced_ensemble["lgb"],
        "lgb_encoder": advanced_ensemble["encoder"],
        "calibrator": candidate_calibrator,
        "odi_specialist": odi_specialist,
        "feature_columns": advanced_features,
        "categorical_columns": advanced_categorical,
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
    print("ADVANCED_MODEL_FORMAT_REGRESSIONS=" + json.dumps(format_regressions))
    print("ADVANCED_MODEL_COMPETITION_REGRESSIONS=" + json.dumps(competition_regressions))
    print("ADVANCED_MODEL_SELECTED_ROUTES=" + json.dumps(selected_routes, sort_keys=True))
    print("ADVANCED_MODEL_PROMOTION_READY=FALSE")
    print("ADVANCED_MODEL_BASELINE_FEATURE_COUNT=" + str(len(baseline_features)))
    print("ADVANCED_MODEL_FEATURE_COUNT=" + str(len(advanced_features)))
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
