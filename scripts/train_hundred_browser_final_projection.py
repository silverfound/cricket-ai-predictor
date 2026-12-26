#!/usr/bin/env python3
"""Train a numerical-only, browser-compatible The Hundred final-score head.

This is an isolated score-regression component. It does not retrain the winner
classifier or touch any existing production model artifact.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

import joblib
import numpy as np
import pandas as pd
from catboost import CatBoostRegressor, Pool
from sklearn.feature_extraction import DictVectorizer
from sklearn.metrics import mean_absolute_error, mean_squared_error

from scripts.export_checkpoint_browser_model import _json_raw_probability
from scripts.train_checkpoint_scenarios import CATEGORICAL, NUMERIC


def _feature_row(row: dict) -> dict[str, float]:
    result: dict[str, float] = {}
    for name in CATEGORICAL:
        value = row.get(name)
        if value is None or pd.isna(value) or str(value).strip() == "":
            value = "__UNKNOWN__"
        result[f"cat|{name}|{value}"] = 1.0
    for name in [*NUMERIC, "target_checkpoint"]:
        value = pd.to_numeric(pd.Series([row.get(name)]), errors="coerce").iloc[0]
        result[f"num|{name}"] = float(value) if pd.notna(value) else -1.0
    return result


def _feature_maps(vectorizer: DictVectorizer) -> dict:
    categorical_indices: dict[str, dict[str, int]] = {name: {} for name in CATEGORICAL}
    numeric_indices: dict[str, int] = {}
    for name, index in vectorizer.vocabulary_.items():
        kind, field, *value = name.split("|", 2)
        if kind == "cat" and value:
            categorical_indices.setdefault(field, {})[value[0]] = int(index)
        elif kind == "num":
            numeric_indices[field] = int(index)
    return {
        "count": len(vectorizer.feature_names_),
        "categorical_indices": categorical_indices,
        "numeric_indices": numeric_indices,
    }


def train(input_path: Path, model_path: Path, component_path: Path, report_path: Path) -> dict:
    if len(NUMERIC) != 200 or len(CATEGORICAL) != 8:
        raise RuntimeError(f"Unexpected feature schema: {len(NUMERIC)} numeric, {len(CATEGORICAL)} categorical")
    rows = json.loads(input_path.read_text(encoding="utf-8"))
    frame = pd.DataFrame(rows)
    frame["date"] = pd.to_datetime(frame["date"], errors="coerce")
    frame["target_checkpoint"] = 20
    train_mask = frame["date"] < pd.Timestamp("2024-01-01")
    calibration_mask = (frame["date"] >= pd.Timestamp("2024-01-01")) & (frame["date"] < pd.Timestamp("2025-01-01"))
    test_mask = frame["date"] >= pd.Timestamp("2025-01-01")
    if min(int(train_mask.sum()), int(calibration_mask.sum()), int(test_mask.sum())) < 100:
        raise RuntimeError("Insufficient chronological Hundred states for final-score validation")

    records = [_feature_row(row) for row in frame.to_dict("records")]
    vectorizer = DictVectorizer(sparse=True, sort=True)
    x_train = vectorizer.fit_transform([records[i] for i in np.flatnonzero(train_mask.to_numpy())])
    x_cal = vectorizer.transform([records[i] for i in np.flatnonzero(calibration_mask.to_numpy())])
    x_test = vectorizer.transform([records[i] for i in np.flatnonzero(test_mask.to_numpy())])

    current_runs = pd.to_numeric(frame["runs"], errors="coerce")
    final_runs = pd.to_numeric(frame["final_innings_runs"], errors="coerce")
    target_remaining = (final_runs - current_runs).clip(lower=0)
    y_train = target_remaining.loc[train_mask].to_numpy(dtype=float)
    y_cal = target_remaining.loc[calibration_mask].to_numpy(dtype=float)
    y_test = target_remaining.loc[test_mask].to_numpy(dtype=float)

    model = CatBoostRegressor(
        iterations=600,
        depth=6,
        learning_rate=0.04,
        loss_function="RMSE",
        eval_metric="MAE",
        l2_leaf_reg=6,
        random_seed=42,
        verbose=False,
        allow_writing_files=False,
        thread_count=4,
    )
    feature_names = list(vectorizer.feature_names_)
    train_pool = Pool(x_train, y_train, feature_names=feature_names)
    calibration_pool = Pool(x_cal, y_cal, feature_names=feature_names)
    model.fit(train_pool, eval_set=calibration_pool, early_stopping_rounds=70, verbose=False)

    predicted_remaining = np.maximum(0.0, model.predict(x_test))
    test_frame = frame.loc[test_mask].copy()
    predicted_total = pd.to_numeric(test_frame["runs"]).to_numpy(dtype=float) + predicted_remaining
    innings = pd.to_numeric(test_frame["innings"]).to_numpy(dtype=int)
    targets = pd.to_numeric(test_frame["target"], errors="coerce").fillna(0).to_numpy(dtype=float)
    predicted_total = np.where((innings == 2) & (targets > 0), np.minimum(targets, predicted_total), predicted_total)
    actual_total = pd.to_numeric(test_frame["final_innings_runs"]).to_numpy(dtype=float)

    mae_remaining = float(mean_absolute_error(y_test, predicted_remaining))
    rmse_remaining = float(mean_squared_error(y_test, predicted_remaining) ** 0.5)
    mae_total = float(mean_absolute_error(actual_total, predicted_total))
    rmse_total = float(mean_squared_error(actual_total, predicted_total) ** 0.5)
    by_innings = {}
    for innings_value in (1, 2):
        mask = innings == innings_value
        by_innings[str(innings_value)] = {
            "test_states": int(mask.sum()),
            "mae_total_score": float(mean_absolute_error(actual_total[mask], predicted_total[mask])),
            "rmse_total_score": float(mean_squared_error(actual_total[mask], predicted_total[mask]) ** 0.5),
            "mae_remaining_runs": float(mean_absolute_error(y_test[mask], predicted_remaining[mask])),
        }

    model_json_path = model_path.with_name(model_path.stem + "_catboost.json")
    model.save_model(str(model_json_path), format="json")
    model_json = json.loads(model_json_path.read_text(encoding="utf-8"))
    sample_count = min(128, x_test.shape[0])
    dense_sample = x_test[:sample_count].toarray()
    expected = model.predict(x_test[:sample_count])
    reproduced = np.asarray([_json_raw_probability(model_json, row) for row in dense_sample], dtype=float)
    parity_error = float(np.max(np.abs(expected - reproduced))) if sample_count else 0.0

    def _json_variant(row, use_flat=True, use_scale=True, use_bias=True):
        score = 0.0
        float_features = (model_json.get("features_info") or {}).get("float_features") or []
        for tree in model_json.get("oblivious_trees") or []:
            leaf_index = 0
            for bit, split in enumerate(tree.get("splits") or []):
                float_index = int(split["float_feature_index"])
                meta = float_features[float_index] if float_index < len(float_features) else {}
                flat_index = meta.get("flat_feature_index")
                if flat_index is None:
                    flat_index = meta.get("feature_index", float_index)
                vector_index = int(flat_index) if use_flat else float_index
                value = float(np.float32(row[vector_index]))
                if np.isfinite(value) and value > float(split["border"]):
                    leaf_index |= 1 << bit
            score += float(tree["leaf_values"][leaf_index])
        scale, bias = model_json.get("scale_and_bias", [1.0, [0.0]])
        if use_scale:
            score *= float(scale)
        if use_bias:
            score += float((bias or [0.0])[0])
        return score

    variants = {
        "flat_scale_bias": [_json_variant(row, True, True, True) for row in dense_sample],
        "flat_no_bias": [_json_variant(row, True, True, False) for row in dense_sample],
        "compact_scale_bias": [_json_variant(row, False, True, True) for row in dense_sample],
        "compact_no_bias": [_json_variant(row, False, True, False) for row in dense_sample],
        "flat_no_scale_bias": [_json_variant(row, True, False, True) for row in dense_sample],
    }
    variant_errors = {name: float(np.max(np.abs(expected - np.asarray(values)))) for name, values in variants.items()}
    float_features = (model_json.get("features_info") or {}).get("float_features") or []
    nonidentity = [(i, item.get("flat_feature_index")) for i, item in enumerate(float_features)
                   if item.get("flat_feature_index", i) != i]

    validation = {
        "chronological_split": {
            "train_before": "2024-01-01",
            "calibration": "2024 calendar year",
            "test_from": "2025-01-01",
            "train_states": int(train_mask.sum()),
            "calibration_states": int(calibration_mask.sum()),
            "test_states": int(test_mask.sum()),
        },
        "test_mae_remaining_runs": mae_remaining,
        "test_rmse_remaining_runs": rmse_remaining,
        "test_mae_total_score": mae_total,
        "baseline_current_apk_total_score_mae": 15.275,
        "improvement_over_current_apk": float(15.275 - mae_total),
        "test_rmse_total_score": rmse_total,
        "test_metrics_by_innings": by_innings,
        "json_parity_max_abs_error": parity_error,
        "json_parity_variant_errors": variant_errors,
        "model_scale_and_bias": model_json.get("scale_and_bias"),
        "float_feature_count": len(float_features),
        "nonidentity_flat_feature_indexes": nonidentity[:25],
        "best_iteration": int(model.get_best_iteration()),
        "feature_count": len(vectorizer.feature_names_),
        "target_definition": "final_innings_runs minus current runs; add current runs at inference and cap innings two at the target",
        "browser_compatible": True,
        "classifier_retrained": False,
        "old_production_model_files_modified": False,
    }
    component = {
        "component_type": "hundred_final_score_projection",
        "features": _feature_maps(vectorizer),
        "model": model_json,
        "validation": validation,
    }
    component_path.write_text(json.dumps(component, ensure_ascii=False), encoding="utf-8")
    report_path.write_text(json.dumps(validation, ensure_ascii=False, indent=2), encoding="utf-8")
    joblib.dump({
        "model_type": "hundred_final_score_projection_numeric_v1",
        "model": model,
        "vectorizer": vectorizer,
        "feature_names": list(vectorizer.feature_names_),
        "validation": validation,
    }, model_path)
    print("HUNDRED_FINAL_SCORE_PARITY_VARIANTS", json.dumps(variant_errors, sort_keys=True))
    print("HUNDRED_FINAL_SCORE_SCALE_AND_BIAS", json.dumps(model_json.get("scale_and_bias")))
    print("HUNDRED_FINAL_SCORE_FLOAT_FEATURES", len(float_features), "NONIDENTITY", json.dumps(nonidentity[:25]))
    if parity_error > 1e-8:
        raise RuntimeError(f"Hundred final-score JSON parity failed: {parity_error}")
    # Reference measured against the currently deployed shared projection on
    # the same 2025+ Hundred holdout states.
    if mae_total >= 15.275:
        raise RuntimeError(f"Hundred final-score head did not beat current APK projection MAE: {mae_total}")
    model_json_path.unlink(missing_ok=True)
    print("HUNDRED_FINAL_SCORE_REMAINING_MAE", round(mae_remaining, 4))
    print("HUNDRED_FINAL_SCORE_TOTAL_MAE", round(mae_total, 4))
    print("HUNDRED_FINAL_SCORE_TOTAL_RMSE", round(rmse_total, 4))
    print("HUNDRED_FINAL_SCORE_BY_INNINGS", json.dumps(by_innings, sort_keys=True))
    print("HUNDRED_FINAL_SCORE_JSON_PARITY", parity_error)
    print("HUNDRED_FINAL_SCORE_BEST_ITERATION", validation["best_iteration"])
    print("HUNDRED_FINAL_SCORE_FEATURE_COUNT", validation["feature_count"])
    print("CLASSIFIER_RETRAINED", "NO")
    print("OLD_PRODUCTION_MODEL_FILES_MODIFIED", "NO")
    return validation


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--component", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    validation = train(args.input, args.model, args.component, args.report)
    if validation["test_mae_total_score"] >= 15.275:
        raise SystemExit("Hundred final-score model failed the deployed-model improvement gate")


if __name__ == "__main__":
    main()
