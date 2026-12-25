"""Research a conditional ground-aware residual correction without changing production models.

The base projection is trained only before 2024. A separate correction head learns
base-model residuals on 2024 and is evaluated once on 2025. This avoids fitting the
correction against in-sample base predictions and keeps the frozen classifier/Elo
and production browser runtime untouched.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from catboost import CatBoostRegressor, Pool
from sklearn.feature_extraction import DictVectorizer

try:
    from scripts.export_checkpoint_browser_model import _projection_transition_rows, _projection_row_dict
except ModuleNotFoundError as exc:
    if exc.name != "scripts":
        raise
    from export_checkpoint_browser_model import _projection_transition_rows, _projection_row_dict


GROUND_CATEGORICAL = {
    "format", "gender", "competition", "venue", "batting_team",
    "bowling_team", "season", "toss_decision",
}
GROUND_NUMERIC = {
    "innings", "checkpoint", "target_checkpoint", "runs", "wickets",
    "run_rate", "overs_remaining", "target", "runs_required", "required_rate",
    "venue_first_innings_runs_avg_10", "venue_bat_first_win_rate_10",
    "matchup_win_rate_10",
}


def _mae(actual, predicted):
    return float(np.mean(np.abs(np.asarray(actual, dtype=float) - np.asarray(predicted, dtype=float))))


def _ground_feature_indices(feature_names):
    selected = []
    for index, feature in enumerate(feature_names):
        if feature.startswith("cat|"):
            _, name, _ = feature.split("|", 2)
            if name in GROUND_CATEGORICAL:
                selected.append(index)
        elif feature.startswith("num|") and feature[4:] in GROUND_NUMERIC:
            selected.append(index)
    if not selected:
        raise RuntimeError("No conditional ground/state features were found")
    return selected


def train_ground_residual_research(states, output_path, report_path):
    frame = pd.DataFrame(states)
    if frame.empty:
        raise RuntimeError("No checkpoint states were supplied")
    frame["date"] = pd.to_datetime(frame["date"], errors="coerce")
    frame = frame.dropna(subset=["date", "match_id"]).copy()
    transitions = _projection_transition_rows(frame)
    if transitions.empty:
        raise RuntimeError("No within-innings checkpoint transitions were produced")

    train = transitions["date"] < pd.Timestamp("2024-01-01")
    correction_train = (
        (transitions["date"] >= pd.Timestamp("2024-01-01"))
        & (transitions["date"] < pd.Timestamp("2025-01-01"))
    )
    test = transitions["date"] >= pd.Timestamp("2025-01-01")
    counts = {
        "base_train_transitions": int(train.sum()),
        "correction_train_transitions": int(correction_train.sum()),
        "untouched_test_transitions": int(test.sum()),
    }
    if min(counts.values()) < 500:
        raise RuntimeError(f"Insufficient chronological transitions for residual research: {counts}")

    rows = transitions.to_dict("records")
    vectorizer = DictVectorizer(sparse=True, sort=True)
    x_train = vectorizer.fit_transform([_projection_row_dict(row) for row in transitions.loc[train].to_dict("records")])
    x_correction = vectorizer.transform([_projection_row_dict(row) for row in transitions.loc[correction_train].to_dict("records")])
    x_test = vectorizer.transform([_projection_row_dict(row) for row in transitions.loc[test].to_dict("records")])
    feature_names = vectorizer.get_feature_names_out().tolist()
    ground_indices = _ground_feature_indices(feature_names)

    y_train = pd.to_numeric(transitions.loc[train, "remaining_runs"], errors="coerce").to_numpy(float)
    y_correction = pd.to_numeric(transitions.loc[correction_train, "remaining_runs"], errors="coerce").to_numpy(float)
    y_test = pd.to_numeric(transitions.loc[test, "remaining_runs"], errors="coerce").to_numpy(float)

    base = CatBoostRegressor(
        iterations=700, depth=7, learning_rate=0.035, loss_function="RMSE",
        eval_metric="MAE", l2_leaf_reg=6, random_seed=143,
        verbose=False, allow_writing_files=False, thread_count=-1,
    )
    base.fit(Pool(x_train, y_train, feature_names=feature_names))
    base_calibration = np.asarray(base.predict(x_correction), dtype=float)
    base_test = np.maximum(0.0, np.asarray(base.predict(x_test), dtype=float))

    residual_target = y_correction - base_calibration
    x_correction_ground = x_correction[:, ground_indices]
    x_test_ground = x_test[:, ground_indices]
    ground_names = [feature_names[i] for i in ground_indices]
    correction = CatBoostRegressor(
        iterations=350, depth=5, learning_rate=0.025, loss_function="MAE",
        eval_metric="MAE", l2_leaf_reg=12, random_seed=244,
        verbose=False, allow_writing_files=False, thread_count=-1,
    )
    correction.fit(Pool(x_correction_ground, residual_target, feature_names=ground_names))
    residual_test = np.asarray(correction.predict(x_test_ground), dtype=float)
    corrected_test = np.maximum(0.0, base_test + residual_test)

    test_frame = transitions.loc[test].reset_index(drop=True).copy()
    actual_mae = _mae(y_test, base_test)
    corrected_mae = _mae(y_test, corrected_test)
    report = {
        "research_only": True,
        "production_changed": False,
        "old_classifier_or_elo_touched": False,
        "method": "base projection trained before 2024; conditional ground/state residual head trained on 2024 out-of-time base residuals; evaluated on 2025",
        "chronological_split": counts,
        "features": {
            "ground_correction_feature_count": len(ground_indices),
            "ground_correction_feature_names": ground_names,
        },
        "holdout_2025": {
            "transitions": int(len(test_frame)),
            "base_mae_remaining_runs": actual_mae,
            "ground_corrected_mae_remaining_runs": corrected_mae,
            "mae_delta_corrected_minus_base": corrected_mae - actual_mae,
            "relative_mae_change_pct": (100.0 * (corrected_mae - actual_mae) / actual_mae) if actual_mae else 0.0,
            "correction_nonzero_rate": float((np.abs(residual_test) > 1e-8).mean()),
        },
        "by_format_gender_innings": {},
        "by_venue": {},
        "acceptance_rule": "Do not enable correction unless total holdout MAE improves and no adequately sampled format/gender/innings segment materially regresses; report coverage and sample counts.",
    }
    for keys, group in test_frame.assign(
        actual=y_test, base=base_test, corrected=corrected_test
    ).groupby(["format", "gender", "innings"], dropna=False):
        mask = (
            test_frame["format"].eq(keys[0])
            & test_frame["gender"].eq(keys[1])
            & pd.to_numeric(test_frame["innings"], errors="coerce").eq(keys[2])
        ).to_numpy()
        if int(mask.sum()) < 30:
            continue
        report["by_format_gender_innings"]["|".join(map(str, keys))] = {
            "transitions": int(mask.sum()),
            "base_mae": _mae(y_test[mask], base_test[mask]),
            "corrected_mae": _mae(y_test[mask], corrected_test[mask]),
        }
    scored = test_frame.assign(actual=y_test, base=base_test, corrected=corrected_test)
    for keys, group in scored.groupby(["format", "gender", "venue", "innings", "target_checkpoint"], dropna=False):
        matches = int(group["match_id"].nunique())
        if matches < 5:
            continue
        key = "|".join(map(str, keys))
        report["by_venue"][key] = {
            "matches": matches, "transitions": int(len(group)),
            "base_mae": _mae(group["actual"], group["base"]),
            "corrected_mae": _mae(group["actual"], group["corrected"]),
        }

    Path(report_path).parent.mkdir(parents=True, exist_ok=True)
    Path(report_path).write_text(json.dumps(report, indent=2), encoding="utf-8")
    joblib.dump({
        "model_type": "research_ground_residual_correction_only",
        "base_projection": base,
        "ground_correction": correction,
        "vectorizer": vectorizer,
        "ground_feature_indices": ground_indices,
        "ground_feature_names": ground_names,
        "validation": report,
    }, output_path)
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--states", default="/tmp/checkpoint_states.json")
    parser.add_argument("--output", default="/tmp/ground_residual_research.joblib")
    parser.add_argument("--report", default="/tmp/ground_residual_research_report.json")
    args = parser.parse_args()
    states = json.loads(Path(args.states).read_text(encoding="utf-8"))
    report = train_ground_residual_research(states, args.output, args.report)
    print("GROUND_RESIDUAL_REPORT=" + str(args.report))
    print("GROUND_RESIDUAL_HOLDOUT=" + json.dumps(report["holdout_2025"], sort_keys=True))


if __name__ == "__main__":
    main()
