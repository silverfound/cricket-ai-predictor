"""Export a browser-safe numerical-only checkpoint model with exact parity checks.

Categorical inputs are one-hot expanded before training so CatBoost emits only
FloatFeature splits; the JSON evaluator can then reproduce Python probabilities.
The original research artifact and production model files are never modified.
"""
from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from catboost import CatBoostClassifier, Pool
from sklearn.feature_extraction import DictVectorizer
from sklearn.linear_model import LogisticRegression

try:
    from scripts.train_checkpoint_scenarios import CATEGORICAL, NUMERIC, _logit, _metrics
except ModuleNotFoundError as exc:
    if exc.name != "scripts":
        raise
    from train_checkpoint_scenarios import CATEGORICAL, NUMERIC, _logit, _metrics


def _row_dict(row):
    values = {}
    for name in CATEGORICAL:
        value = str(row.get(name) if pd.notna(row.get(name)) else "__UNKNOWN__")
        values[f"cat|{name}|{value}"] = 1.0
    for name in NUMERIC:
        value = pd.to_numeric(pd.Series([row.get(name)]), errors="coerce").iloc[0]
        values[f"num|{name}"] = float(value) if pd.notna(value) else -1.0
    return values


def _json_raw_probability(model_json, row):
    score = 0.0
    for tree in model_json["oblivious_trees"]:
        leaf_index = 0
        for bit, split in enumerate(tree.get("splits") or []):
            value = float(row[split["float_feature_index"]])
            if np.isfinite(value) and value > float(split["border"]):
                leaf_index |= 1 << bit
        score += float(tree["leaf_values"][leaf_index])
    scale, bias = model_json.get("scale_and_bias", [1.0, [0.0]])
    return score * float(scale) + float((bias or [0.0])[0])


def _sigmoid(value):
    return 1.0 / (1.0 + np.exp(-np.clip(value, -40, 40)))


def export_browser_model(states_path, research_artifact_path, output_path):
    frame = pd.DataFrame(json.loads(Path(states_path).read_text(encoding="utf-8")))
    frame["date"] = pd.to_datetime(frame["date"], errors="coerce")
    frame = frame.dropna(subset=["date", "match_id", "batting_team_won"]).copy()
    frame["batting_team_won"] = pd.to_numeric(frame["batting_team_won"], errors="coerce")
    frame = frame.dropna(subset=["batting_team_won"])
    frame["batting_team_won"] = frame["batting_team_won"].astype(int)
    train = frame["date"] < pd.Timestamp("2024-01-01")
    calibration = (frame["date"] >= pd.Timestamp("2024-01-01")) & (frame["date"] < pd.Timestamp("2025-01-01"))
    test = frame["date"] >= pd.Timestamp("2025-01-01")
    counts = {"train_states": int(train.sum()), "calibration_states": int(calibration.sum()), "test_states": int(test.sum())}
    if min(counts.values()) < 1000:
        raise RuntimeError(f"Insufficient chronological browser-model states: {counts}")

    vectorizer = DictVectorizer(sparse=True, sort=True)
    x_train = vectorizer.fit_transform([_row_dict(row) for row in frame.loc[train].to_dict("records")])
    x_cal = vectorizer.transform([_row_dict(row) for row in frame.loc[calibration].to_dict("records")])
    x_test = vectorizer.transform([_row_dict(row) for row in frame.loc[test].to_dict("records")])
    names = vectorizer.get_feature_names_out().tolist()
    train_pool = Pool(x_train, frame.loc[train, "batting_team_won"].to_numpy(int), feature_names=names)
    model = CatBoostClassifier(iterations=500, depth=7, learning_rate=0.035, loss_function="Logloss",
                               eval_metric="Logloss", l2_leaf_reg=6, random_seed=142,
                               verbose=False, allow_writing_files=False, thread_count=-1)
    model.fit(train_pool)
    raw_cal = model.predict_proba(Pool(x_cal, feature_names=names))[:, 1]
    raw_test = model.predict_proba(Pool(x_test, feature_names=names))[:, 1]
    y_cal = frame.loc[calibration, "batting_team_won"].to_numpy(int)
    y_test = frame.loc[test, "batting_team_won"].to_numpy(int)
    calibrator = None
    if len(np.unique(y_cal)) == 2:
        calibrator = LogisticRegression(C=1e6, solver="lbfgs", random_state=142)
        calibrator.fit(_logit(raw_cal), y_cal)
        calibrated = calibrator.predict_proba(_logit(raw_test))[:, 1]
    else:
        calibrated = raw_test

    with tempfile.TemporaryDirectory() as directory:
        model_path = Path(directory) / "catboost_numeric.json"
        model.save_model(str(model_path), format="json")
        model_json = json.loads(model_path.read_text(encoding="utf-8"))
    features_info = model_json.get("features_info") or {}
    if features_info.get("categorical_features") or features_info.get("ctrs"):
        raise RuntimeError("Exported browser model unexpectedly contains categorical CTR features")

    sample = x_test[:min(128, x_test.shape[0])].toarray()
    expected_raw = model.predict_proba(x_test[:len(sample)])[:, 1]
    json_raw = np.asarray([_sigmoid(_json_raw_probability(model_json, row)) for row in sample])
    max_raw_error = float(np.max(np.abs(expected_raw - json_raw))) if len(sample) else 0.0
    if max_raw_error > 1e-10:
        raise RuntimeError(f"Browser JSON parity failed: max raw probability error {max_raw_error}")

    vocab, numeric_indices = {}, {}
    for feature, index in vectorizer.vocabulary_.items():
        if feature.startswith("cat|"):
            _, name, value = feature.split("|", 2)
            vocab.setdefault(name, {})[value] = int(index)
        elif feature.startswith("num|"):
            numeric_indices[feature[4:]] = int(index)
    calibration_data = None if calibrator is None else {
        "coefficient": float(calibrator.coef_[0][0]),
        "intercept": float(calibrator.intercept_[0]),
    }
    research = joblib.load(research_artifact_path)
    report = {
        "model_type": "checkpoint_scenario_browser_numeric_v1",
        "features": {"count": len(names), "categorical_indices": vocab, "numeric_indices": numeric_indices},
        "model": model_json,
        "calibrator": calibration_data,
        "inference_profiles": research["inference_profiles"],
        "validation": {
            "chronological_split": {"train_before": "2024-01-01", "calibration": "2024 calendar year",
                                    "test_from": "2025-01-01", **counts},
            "test_metrics": _metrics(y_test, calibrated),
            "raw_json_parity_max_abs_error": max_raw_error,
            "test_states": int(len(y_test)),
        },
        "probability_semantics": "Calibrated batting-side match-win probability for the supplied completed-over checkpoint state.",
        "source_scope": "International ODI, International T20 and verified Cricsheet-covered T20 leagues only.",
    }
    Path(output_path).write_text(json.dumps(report, separators=(",", ":")), encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--research-artifact", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    result = export_browser_model(args.input, args.research_artifact, args.output)
    print("BROWSER_MODEL_VALIDATION=" + json.dumps(result["validation"], sort_keys=True))
    print("BROWSER_MODEL_FEATURES=" + str(result["features"]["count"]))


if __name__ == "__main__":
    main()
