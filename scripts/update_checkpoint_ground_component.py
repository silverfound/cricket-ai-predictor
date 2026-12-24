"""Refresh only the historical ground component of a frozen browser model.

This script deliberately does not fit, retrain, calibrate, or export any ML model.
It replaces venue and venue/team/opponent history profiles and the descriptive
historical-record card while preserving all classifier/projection model bytes.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path

import pandas as pd

try:
    from scripts.train_checkpoint_scenarios import _build_inference_profiles
    from scripts.export_checkpoint_browser_model import _build_historical_record_profiles
except ModuleNotFoundError as exc:
    if exc.name != "scripts":
        raise
    from train_checkpoint_scenarios import _build_inference_profiles
    from export_checkpoint_browser_model import _build_historical_record_profiles


GROUND_SCENARIO_LEVELS = (
    "exact:",
    "cross_competition:",
    "venue_batting_team:",
    "venue_bowling_team:",
    "venue:",
)
LOCKED_MODEL_FIELDS = (
    "model",
    "innings_score_projection",
    "calibrator",
    "features",
    "validation",
    "probability_semantics",
    "source_scope",
    "adaptive_era_features",
)


def _sha256_json(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def merge_ground_component(browser_model, generated_profiles, historical_records, dataset_sha256):
    """Replace only ground-related profiles and return a verifiable change report."""
    if browser_model.get("model_type") != "checkpoint_scenario_browser_numeric_v1":
        raise ValueError("Unexpected frozen browser model type")
    if not isinstance(generated_profiles.get("venue"), dict) or not generated_profiles["venue"]:
        raise ValueError("New ground component has no venue profiles")
    generated_scenarios = generated_profiles.get("venue_batting_bowling_scenarios")
    if not isinstance(generated_scenarios, dict):
        raise ValueError("New ground component has no venue/team/opponent scenario profiles")

    before_fingerprint = _sha256_json({key: browser_model.get(key) for key in LOCKED_MODEL_FIELDS})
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

    profiles["venue"] = generated_profiles["venue"]
    profiles["venue_batting_bowling_scenarios"] = {**non_ground, **new_ground}
    profiles["historical_records"] = historical_records
    updated["inference_profiles"] = profiles
    updated["ground_component_metadata"] = {
        "component": "historical_ground_profiles",
        "schema_version": 1,
        "source_dataset_sha256": dataset_sha256,
        "venue_profile_count": len(generated_profiles["venue"]),
        "ground_scenario_profile_count": len(new_ground),
        "preserved_non_ground_scenario_profile_count": len(non_ground),
        "historical_record_sections": sorted(historical_records.keys()),
        "ml_retraining_performed": False,
        "model_fingerprint": before_fingerprint,
    }

    after_fingerprint = _sha256_json({key: updated.get(key) for key in LOCKED_MODEL_FIELDS})
    if before_fingerprint != after_fingerprint:
        raise RuntimeError("Frozen classifier/projection/calibration payload changed during ground update")
    report = {
        "status": "ground_component_updated",
        "ml_retraining_performed": False,
        "model_weights_changed": False,
        "model_fingerprint_before": before_fingerprint,
        "model_fingerprint_after": after_fingerprint,
        "venue_profiles": len(generated_profiles["venue"]),
        "ground_scenario_profiles": len(new_ground),
        "preserved_non_ground_scenario_profiles": len(non_ground),
        "historical_record_sections": sorted(historical_records.keys()),
        "source_dataset_sha256": dataset_sha256,
    }
    return updated, report


def update_ground_component(states_path, browser_model_path, coverage_path, output_path, report_path):
    states_bytes = Path(states_path).read_bytes()
    coverage_bytes = Path(coverage_path).read_bytes()
    dataset_sha256 = hashlib.sha256(states_bytes + b"\0" + coverage_bytes).hexdigest()
    states = json.loads(states_bytes.decode("utf-8"))
    if not isinstance(states, list) or not states:
        raise ValueError("Checkpoint state dataset is empty")

    frame = pd.DataFrame(states)
    frame["date"] = pd.to_datetime(frame["date"], errors="coerce")
    frame = frame.dropna(subset=["date", "match_id", "batting_team_won"]).copy()
    if frame.empty:
        raise ValueError("No valid dated checkpoint states are available")
    # The profiles are descriptive, historical lookup tables. No classifier,
    # probability calibrator, or score-projection estimator is fitted here.
    generated_profiles = _build_inference_profiles(frame)
    historical_records = _build_historical_record_profiles(frame)
    coverage = json.loads(coverage_bytes.decode("utf-8"))
    historical_records["player_patterns"] = coverage.get("player_patterns", [])

    browser_model = json.loads(Path(browser_model_path).read_text(encoding="utf-8"))
    updated, report = merge_ground_component(
        browser_model, generated_profiles, historical_records, dataset_sha256
    )
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    Path(report_path).parent.mkdir(parents=True, exist_ok=True)
    Path(output_path).write_text(json.dumps(updated, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    Path(report_path).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("GROUND_COMPONENT_REPORT=" + str(report_path))
    print("GROUND_COMPONENT_RESULT=" + json.dumps(report, sort_keys=True))
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--states", default="/tmp/checkpoint_states.json")
    parser.add_argument("--browser-model", default="/tmp/frozen-base/checkpoint_scenario_browser.json")
    parser.add_argument("--coverage", default="/tmp/checkpoint_coverage.json")
    parser.add_argument("--output", default="/tmp/checkpoint_scenario_browser.json")
    parser.add_argument("--report", default="/tmp/checkpoint_ground_component_report.json")
    args = parser.parse_args()
    update_ground_component(args.states, args.browser_model, args.coverage, args.output, args.report)


if __name__ == "__main__":
    main()
