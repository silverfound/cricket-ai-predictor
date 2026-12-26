"""Refresh ground profiles and train only the missing dynamic projection component.

The previously trained browser classifier, its feature schema and calibration are
frozen. This script fits one separate state->future-checkpoint regressor, updates
ground-only history profiles, and verifies the classifier payload is unchanged.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import tempfile
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from catboost import CatBoostRegressor, Pool
from sklearn.feature_extraction import DictVectorizer

try:
    from scripts.train_checkpoint_scenarios import _build_inference_profiles
    from scripts.export_checkpoint_browser_model import (
        _build_historical_record_profiles,
        _projection_transition_rows,
        _projection_row_dict,
        _json_raw_probability,
        _venue_ablation,
        _evaluate_dynamic_scenario_forecasts,
    )
except ModuleNotFoundError as exc:
    if exc.name != "scripts":
        raise
    from train_checkpoint_scenarios import _build_inference_profiles
    from export_checkpoint_browser_model import (
        _build_historical_record_profiles,
        _projection_transition_rows,
        _projection_row_dict,
        _json_raw_probability,
        _venue_ablation,
        _evaluate_dynamic_scenario_forecasts,
    )


GROUND_SCENARIO_LEVELS = (
    "exact:",
    "cross_competition:",
    "venue_batting_team:",
    "venue_bowling_team:",
    "venue:",
)
LOCKED_CLASSIFIER_FIELDS = (
    "model",
    "features",
    "calibrator",
    "probability_semantics",
    "source_scope",
    "adaptive_era_features",
)


def _sha256_json(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def train_female_t20i_projection(transitions, pooled_test_predictions, pooled_test_frame):
    """Train an isolated Women's T20I score head; never touches the winner classifier."""
    subset = transitions[
        transitions["format"].astype(str).eq("T20I") &
        transitions["gender"].astype(str).str.lower().eq("female")
    ].copy()
    train = subset["date"] < pd.Timestamp("2025-01-01")
    test = subset["date"] >= pd.Timestamp("2025-01-01")
    counts = {
        "female_t20i_train_transitions": int(train.sum()),
        "female_t20i_test_transitions": int(test.sum()),
        "female_t20i_test_matches": int(subset.loc[test, "match_id"].nunique()),
    }
    if counts["female_t20i_train_transitions"] < 300 or counts["female_t20i_test_transitions"] < 100 or counts["female_t20i_test_matches"] < 20:
        raise RuntimeError(f"Insufficient female T20I chronological data for a dedicated head: {counts}")
    vectorizer = DictVectorizer(sparse=True, sort=True)
    x_train = vectorizer.fit_transform([_projection_row_dict(r) for r in subset.loc[train].to_dict("records")])
    x_test = vectorizer.transform([_projection_row_dict(r) for r in subset.loc[test].to_dict("records")])
    names = vectorizer.get_feature_names_out().tolist()
    y_train = pd.to_numeric(subset.loc[train, "remaining_runs"], errors="coerce").to_numpy(float)
    y_test = pd.to_numeric(subset.loc[test, "remaining_runs"], errors="coerce").to_numpy(float)
    model = CatBoostRegressor(iterations=700, depth=7, learning_rate=0.035,
        loss_function="RMSE", eval_metric="MAE", l2_leaf_reg=6,
        random_seed=314, verbose=False, allow_writing_files=False, thread_count=-1)
    model.fit(Pool(x_train, y_train, feature_names=names))
    predictions = np.maximum(0.0, model.predict(x_test))
    errors = np.abs(y_test - predictions)
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "female_t20i_projection.json"
        model.save_model(str(path), format="json")
        model_json = json.loads(path.read_text(encoding="utf-8"))
    info = model_json.get("features_info") or {}
    if info.get("categorical_features") or info.get("ctrs"):
        raise RuntimeError("Women's T20I projection contains unsupported categorical CatBoost features")
    sample = x_test[:min(128, x_test.shape[0])].toarray()
    parity = np.asarray([_json_raw_probability(model_json, row) for row in sample])
    parity_error = float(np.max(np.abs(model.predict(x_test[:len(sample)]) - parity))) if len(sample) else 0.0
    if parity_error > 1e-8:
        raise RuntimeError(f"Women's T20I projection JSON parity failed: {parity_error}")
    cat, num = {}, {}
    for feature, index in vectorizer.vocabulary_.items():
        if feature.startswith("cat|"):
            _, name, value = feature.split("|", 2)
            cat.setdefault(name, {})[value] = int(index)
        elif feature.startswith("num|"):
            num[feature[4:]] = int(index)
    holdout = subset.loc[test].reset_index(drop=True)
    pooled_mask = (
        pooled_test_frame["format"].astype(str).eq("T20I") &
        pooled_test_frame["gender"].astype(str).str.lower().eq("female")
    ).to_numpy()
    pooled_predictions = np.maximum(0.0, np.asarray(pooled_test_predictions, dtype=float)[pooled_mask])
    if len(pooled_predictions) != len(y_test):
        raise RuntimeError("Pooled-vs-Women's T20I holdout rows are not aligned")
    pooled_mae = float(np.mean(np.abs(y_test - pooled_predictions)))
    by_checkpoint = {}
    for checkpoint in (6, 10, 15, 20):
        mask = pd.to_numeric(holdout["target_checkpoint"], errors="coerce").eq(checkpoint).to_numpy()
        if mask.any():
            by_checkpoint[str(checkpoint)] = {
                "transitions": int(mask.sum()),
                "mae_remaining_runs": float(np.mean(errors[mask])),
                "rmse_remaining_runs": float(np.sqrt(np.mean(errors[mask] ** 2))),
            }
    return {
        "component_type": "female_t20i_checkpoint_projection",
        "format": "T20I", "gender": "female",
        "features": {"count": len(names), "categorical_indices": cat, "numeric_indices": num},
        "model": model_json,
        "validation": {**counts, "chronological_split": "train before 2025-01-01; test from 2025-01-01",
            "mae_remaining_runs": float(np.mean(errors)),
            "rmse_remaining_runs": float(np.sqrt(np.mean((y_test - predictions) ** 2))),
            "by_target_checkpoint": by_checkpoint, "json_parity_max_abs_error": parity_error,
            "pooled_baseline_mae_remaining_runs_same_holdout": pooled_mae,
            "mae_improvement_vs_pooled_baseline": pooled_mae - float(np.mean(errors))}
    }


def train_projection_component(frame, output_path):
    """Fit only the new within-innings remaining-runs projection component."""
    transitions = _projection_transition_rows(frame)
    if transitions.empty:
        raise ValueError("No within-innings checkpoint transitions were produced")
    train = transitions["date"] < pd.Timestamp("2024-01-01")
    calibration = ((transitions["date"] >= pd.Timestamp("2024-01-01")) &
                   (transitions["date"] < pd.Timestamp("2025-01-01")))
    test = transitions["date"] >= pd.Timestamp("2025-01-01")
    counts = {
        "train_transitions": int(train.sum()),
        "calibration_transitions": int(calibration.sum()),
        "test_transitions": int(test.sum()),
        "first_innings_test_transitions": int((test & pd.to_numeric(transitions["innings"], errors="coerce").eq(1)).sum()),
        "second_innings_test_transitions": int((test & pd.to_numeric(transitions["innings"], errors="coerce").eq(2)).sum()),
    }
    if min(counts.values()) < 500:
        raise RuntimeError(f"Insufficient chronological projection transitions: {counts}")

    vectorizer = DictVectorizer(sparse=True, sort=True)
    x_train = vectorizer.fit_transform(
        [_projection_row_dict(row) for row in transitions.loc[train].to_dict("records")]
    )
    x_test = vectorizer.transform(
        [_projection_row_dict(row) for row in transitions.loc[test].to_dict("records")]
    )
    feature_names = vectorizer.get_feature_names_out().tolist()
    y_train = pd.to_numeric(transitions.loc[train, "remaining_runs"], errors="coerce").to_numpy(float)
    y_test = pd.to_numeric(transitions.loc[test, "remaining_runs"], errors="coerce").to_numpy(float)

    projection_model = CatBoostRegressor(
        iterations=700, depth=7, learning_rate=0.035,
        loss_function="RMSE", eval_metric="MAE", l2_leaf_reg=6,
        random_seed=143, verbose=False, allow_writing_files=False, thread_count=-1,
    )
    projection_model.fit(Pool(x_train, y_train, feature_names=feature_names))
    predictions = np.maximum(0.0, projection_model.predict(x_test))
    errors = np.abs(y_test - predictions)
    mae = float(np.mean(errors))
    rmse = float(np.sqrt(np.mean((y_test - predictions) ** 2)))

    with tempfile.TemporaryDirectory() as directory:
        model_path = Path(directory) / "innings_score_projection.json"
        projection_model.save_model(str(model_path), format="json")
        model_json = json.loads(model_path.read_text(encoding="utf-8"))
    info = model_json.get("features_info") or {}
    if info.get("categorical_features") or info.get("ctrs"):
        raise RuntimeError("Projection export contains categorical CTRs; browser parity is not safe")
    sample = x_test[:min(128, x_test.shape[0])].toarray()
    expected = projection_model.predict(x_test[:len(sample)])
    reproduced = np.asarray([_json_raw_probability(model_json, row) for row in sample])
    parity_error = float(np.max(np.abs(expected - reproduced))) if len(sample) else 0.0
    if parity_error > 1e-8:
        raise RuntimeError(f"Projection JSON parity failed: {parity_error}")

    categorical_indices, numeric_indices = {}, {}
    for feature, index in vectorizer.vocabulary_.items():
        if feature.startswith("cat|"):
            _, name, value = feature.split("|", 2)
            categorical_indices.setdefault(name, {})[value] = int(index)
        elif feature.startswith("num|"):
            numeric_indices[feature[4:]] = int(index)

    test_frame = transitions.loc[test].reset_index(drop=True)
    by_innings = {}
    for innings_number in (1, 2):
        mask = pd.to_numeric(test_frame["innings"], errors="coerce").eq(innings_number).to_numpy()
        if not mask.any():
            raise RuntimeError(f"No holdout projection transitions for innings {innings_number}")
        inning_errors = errors[mask]
        by_innings[str(innings_number)] = {
            "test_transitions": int(mask.sum()),
            "mae_remaining_runs": float(np.mean(inning_errors)),
            "rmse_remaining_runs": float(np.sqrt(np.mean(inning_errors ** 2))),
        }

    # Evaluate ground scenarios only against profiles that pre-date the holdout.
    validation_frame = frame.loc[frame["date"] < pd.Timestamp("2025-01-01")]
    validation_profiles = _build_inference_profiles(validation_frame)
    ground_validation = _evaluate_dynamic_scenario_forecasts(
        test_frame, predictions, validation_profiles
    )
    venue_ablation = _venue_ablation(x_test, feature_names, projection_model, y_test)

    female_t20i_component = train_female_t20i_projection(transitions, np.maximum(0.0, projection_model.predict(x_test)), transitions.loc[test].reset_index(drop=True))
    component = {
        "component_type": "checkpoint_state_to_future_checkpoint_projection",
        "female_t20i_projection": female_t20i_component,
        "features": {
            "count": len(feature_names),
            "categorical_indices": categorical_indices,
            "numeric_indices": numeric_indices,
        },
        "model": model_json,
        "validation": {
            "chronological_split": {
                "train_before": "2024-01-01",
                "calibration": "2024 calendar year",
                "test_from": "2025-01-01",
                **counts,
            },
            "test_mae_remaining_runs": mae,
            "test_rmse_remaining_runs": rmse,
            "test_metrics_by_innings": by_innings,
            "json_parity_max_abs_error": parity_error,
            "venue_feature_ablation": venue_ablation,
            "ground_scenario_holdout_validation": ground_validation,
            "target_definition": (
                "Additional runs from the supplied current checkpoint state to a later "
                "target checkpoint, using current runs, wickets, run rate, remaining "
                "overs and match context."
            ),
        },
    }
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    joblib.dump({
        "model_type": "checkpoint_scenario_projection_component",
        "model": projection_model,
        "vectorizer": vectorizer,
        "feature_names": feature_names,
        "validation": component["validation"],
    }, output_path)
    return component


def merge_ground_component(browser_model, generated_profiles, historical_records,
                           projection_component, dataset_sha256):
    """Replace only ground profiles and projection head; freeze classifier payload."""
    if browser_model.get("model_type") != "checkpoint_scenario_browser_numeric_v1":
        raise ValueError("Unexpected frozen browser model type")
    if not isinstance(generated_profiles.get("venue"), dict) or not generated_profiles["venue"]:
        raise ValueError("New ground component has no venue profiles")
    generated_scenarios = generated_profiles.get("venue_batting_bowling_scenarios")
    if not isinstance(generated_scenarios, dict):
        raise ValueError("New ground component has no venue/team/opponent scenario profiles")
    if projection_component.get("component_type") != "checkpoint_state_to_future_checkpoint_projection":
        raise ValueError("Unexpected projection component type")

    classifier_before = _sha256_json({key: browser_model.get(key) for key in LOCKED_CLASSIFIER_FIELDS})
    updated = copy.deepcopy(browser_model)
    profiles = copy.deepcopy(updated.get("inference_profiles") or {})
    old_scenarios = profiles.get("venue_batting_bowling_scenarios") or {}
    non_ground = {
        key: value for key, value in old_scenarios.items()
        if not key.startswith(GROUND_SCENARIO_LEVELS)
    }
    new_ground = {
        key: value for key, value in generated_scenarios.items()
        if key.startswith(GROUND_SCENARIO_LEVELS)
    }
    if not new_ground:
        raise ValueError("Generated dataset contains no ground-specific scenario profiles")

    old_projection_fingerprint = _sha256_json(updated.get("innings_score_projection"))
    profiles["venue"] = generated_profiles["venue"]
    profiles["venue_batting_bowling_scenarios"] = {**non_ground, **new_ground}
    profiles["historical_records"] = historical_records
    updated["inference_profiles"] = profiles
    updated["innings_score_projection"] = projection_component
    female_head = projection_component.get("female_t20i_projection")
    if not female_head or female_head.get("component_type") != "female_t20i_checkpoint_projection":
        raise ValueError("Dedicated Women's T20I projection head is missing or invalid")
    updated["female_t20i_innings_score_projection"] = female_head

    classifier_after = _sha256_json({key: updated.get(key) for key in LOCKED_CLASSIFIER_FIELDS})
    new_projection_fingerprint = _sha256_json(updated.get("innings_score_projection"))
    if classifier_before != classifier_after:
        raise RuntimeError("Frozen classifier/features/calibration changed during component update")
    if old_projection_fingerprint == new_projection_fingerprint:
        raise RuntimeError("The new dynamic projection component did not replace the previous projection head")

    updated["component_update_metadata"] = {
        "schema_version": 1,
        "source_dataset_sha256": dataset_sha256,
        "full_model_retraining_performed": False,
        "classifier_retrained": False,
        "projection_component_trained": True,
        "ground_profiles_refreshed": True,
        "classifier_fingerprint": classifier_before,
        "projection_component_fingerprint": new_projection_fingerprint,
        "venue_profile_count": len(generated_profiles["venue"]),
        "ground_scenario_profile_count": len(new_ground),
        "preserved_non_ground_scenario_profile_count": len(non_ground),
    }
    report = {
        "status": "ground_and_projection_components_updated",
        "full_model_retraining_performed": False,
        "classifier_retrained": False,
        "projection_component_trained": True,
        "classifier_weights_changed": False,
        "projection_weights_changed": True,
        "classifier_fingerprint_before": classifier_before,
        "classifier_fingerprint_after": classifier_after,
        "projection_component_fingerprint_before": old_projection_fingerprint,
        "projection_component_fingerprint_after": new_projection_fingerprint,
        "venue_profiles": len(generated_profiles["venue"]),
        "ground_scenario_profiles": len(new_ground),
        "preserved_non_ground_scenario_profiles": len(non_ground),
        "historical_record_sections": sorted(historical_records.keys()),
        "projection_validation": projection_component.get("validation", {}),
        "female_t20i_projection_validation": female_head.get("validation", {}),
        "female_t20i_projection_fingerprint": _sha256_json(female_head),
        "source_dataset_sha256": dataset_sha256,
    }
    return updated, report


def update_ground_component(states_path, browser_model_path, coverage_path,
                            output_path, projection_output_path, report_path):
    states_bytes = Path(states_path).read_bytes()
    coverage_bytes = Path(coverage_path).read_bytes()
    dataset_sha256 = hashlib.sha256(states_bytes + b"\0" + coverage_bytes).hexdigest()
    states = json.loads(states_bytes.decode("utf-8"))
    if not isinstance(states, list) or not states:
        raise ValueError("Checkpoint state dataset is empty")

    frame = pd.DataFrame(states)
    frame["date"] = pd.to_datetime(frame["date"], errors="coerce")
    frame["batting_team_won"] = pd.to_numeric(frame["batting_team_won"], errors="coerce")
    frame = frame.dropna(subset=["date", "match_id", "batting_team_won"]).copy()
    if frame.empty:
        raise ValueError("No valid dated checkpoint states are available")

    # Production ground profiles use the full current archive. Holdout metrics
    # inside the projection component use pre-2025 history only.
    generated_profiles = _build_inference_profiles(frame)
    historical_records = _build_historical_record_profiles(frame)
    coverage = json.loads(coverage_bytes.decode("utf-8"))
    historical_records["player_patterns"] = coverage.get("player_patterns", [])

    projection_component = train_projection_component(frame, projection_output_path)
    browser_model = json.loads(Path(browser_model_path).read_text(encoding="utf-8"))
    updated, report = merge_ground_component(
        browser_model, generated_profiles, historical_records,
        projection_component, dataset_sha256
    )
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    Path(report_path).parent.mkdir(parents=True, exist_ok=True)
    Path(output_path).write_text(
        json.dumps(updated, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
    )
    Path(report_path).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("CHECKPOINT_COMPONENT_REPORT=" + str(report_path))
    print("CHECKPOINT_COMPONENT_RESULT=" + json.dumps({
        key: report[key] for key in (
            "full_model_retraining_performed", "classifier_retrained",
            "projection_component_trained", "classifier_weights_changed",
            "projection_weights_changed", "venue_profiles", "ground_scenario_profiles",
        )
    }, sort_keys=True))
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--states", default="/tmp/checkpoint_states.json")
    parser.add_argument("--browser-model", default="/tmp/frozen-base/checkpoint_scenario_browser.json")
    parser.add_argument("--coverage", default="/tmp/checkpoint_coverage.json")
    parser.add_argument("--output", default="/tmp/checkpoint_scenario_browser.json")
    parser.add_argument("--projection-output", default="/tmp/checkpoint_scenario_projection.joblib")
    parser.add_argument("--report", default="/tmp/checkpoint_ground_component_report.json")
    args = parser.parse_args()
    update_ground_component(
        args.states, args.browser_model, args.coverage,
        args.output, args.projection_output, args.report
    )


if __name__ == "__main__":
    main()

# Research workflow refresh trigger: regenerate the isolated frozen-classifier candidate and chronological ground holdout report.
