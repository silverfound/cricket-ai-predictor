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
from catboost import CatBoostClassifier, CatBoostRegressor, Pool
from sklearn.feature_extraction import DictVectorizer
from sklearn.linear_model import LogisticRegression

try:
    from scripts.train_checkpoint_scenarios import CATEGORICAL, NUMERIC, _logit, _metrics, _build_inference_profiles
except ModuleNotFoundError as exc:
    if exc.name != "scripts":
        raise
    from train_checkpoint_scenarios import CATEGORICAL, NUMERIC, _logit, _metrics, _build_inference_profiles


def _row_dict(row):
    values = {}
    for name in CATEGORICAL:
        value = str(row.get(name) if pd.notna(row.get(name)) else "__UNKNOWN__")
        values[f"cat|{name}|{value}"] = 1.0
    for name in NUMERIC:
        value = pd.to_numeric(pd.Series([row.get(name)]), errors="coerce").iloc[0]
        values[f"num|{name}"] = float(value) if pd.notna(value) else -1.0
    return values


# State-aware score projection: each example starts at a completed checkpoint
# (or 0/0 before play) and predicts the runs added by a later checkpoint.
# Current score, wickets, rate and remaining overs are intentional features.
PROJECTION_NUMERIC = list(dict.fromkeys([*NUMERIC, "target_checkpoint"]))
# Venue effects are often conditional on the competition and the two teams.
# Keep these interactions in the isolated projection head only; the frozen
# winner classifier schema and weights remain unchanged.
PROJECTION_CATEGORICAL = [
    *CATEGORICAL, "venue_competition", "venue_batting_team",
    "venue_bowling_team", "venue_matchup",
]


def _projection_category_value(row, name):
    if name in CATEGORICAL:
        value = row.get(name)
        return str(value if pd.notna(value) else "__UNKNOWN__")
    fields = {
        "venue_competition": ("format", "gender", "competition", "venue"),
        "venue_batting_team": ("format", "gender", "venue", "batting_team"),
        "venue_bowling_team": ("format", "gender", "venue", "bowling_team"),
        "venue_matchup": ("format", "gender", "venue", "batting_team", "bowling_team"),
    }
    return "|".join(
        str(row.get(field) if pd.notna(row.get(field)) else "__UNKNOWN__")
        for field in fields[name]
    )


def _projection_row_dict(row):
    values = {}
    for name in PROJECTION_CATEGORICAL:
        value = _projection_category_value(row, name)
        values[f"cat|{name}|{value}"] = 1.0
    for name in PROJECTION_NUMERIC:
        value = pd.to_numeric(pd.Series([row.get(name)]), errors="coerce").iloc[0]
        values[f"num|{name}"] = float(value) if pd.notna(value) else -1.0
    return values


def _projection_chronological_masks(frame):
    """Train on all completed data before 2025; reserve 2025+ as untouched holdout."""
    dates = pd.to_datetime(frame["date"], errors="coerce")
    train = dates < pd.Timestamp("2025-01-01")
    test = dates >= pd.Timestamp("2025-01-01")
    return train, test


def _projection_transition_rows(frame):
    """Build within-innings state -> future-checkpoint run transitions."""
    transitions = []
    for _, group in frame.sort_values("checkpoint").groupby(["match_id", "innings"], sort=False):
        if len(group) < 2:
            continue
        states = group.to_dict("records")
        first = dict(states[0])
        innings = int(pd.to_numeric(pd.Series([first.get("innings")]), errors="coerce").fillna(1).iloc[0])
        max_units = 50 if str(first.get("format")) == "ODI" else 20
        start = dict(first)
        raw_target = pd.to_numeric(pd.Series([first.get("target")]), errors="coerce").iloc[0]
        chase_target = float(raw_target) if pd.notna(raw_target) else 0.0
        start.update({"checkpoint": 0, "runs": 0, "wickets": 0, "run_rate": 0.0,
                      "overs_remaining": max_units, "runs_required": chase_target if innings == 2 else 0,
                      "required_rate": chase_target / max_units if innings == 2 else 0.0})
        for source in [start, *states]:
            source_cp = int(source.get("checkpoint") or 0)
            source_runs = int(source.get("runs") or 0)
            for future in states:
                target_cp = int(future.get("checkpoint") or 0)
                if target_cp <= source_cp:
                    continue
                target_runs = int(future.get("runs") or 0)
                row = dict(source)
                row["target_checkpoint"] = target_cp
                row["remaining_runs"] = max(0, target_runs - source_runs)
                transitions.append(row)
    return pd.DataFrame(transitions)


def _json_raw_probability(model_json, row):
    score = 0.0
    for tree in model_json["oblivious_trees"]:
        leaf_index = 0
        float_features = (model_json.get("features_info") or {}).get("float_features") or []
        for bit, split in enumerate(tree.get("splits") or []):
            float_index = int(split["float_feature_index"])
            meta = float_features[float_index] if float_index < len(float_features) else {}
            flat_index = meta.get("flat_feature_index", meta.get("feature_index", float_index))
            value = float(np.float32(row[int(flat_index)]))
            if np.isfinite(value) and value > float(split["border"]):
                leaf_index |= 1 << bit
        score += float(tree["leaf_values"][leaf_index])
    scale, bias = model_json.get("scale_and_bias", [1.0, [0.0]])
    return score * float(scale) + float((bias or [0.0])[0])


def _sigmoid(value):
    return 1.0 / (1.0 + np.exp(-np.clip(value, -40, 40)))



def _scenario_profile_for_row(profiles, row):
    """Mirror browser runtime fallback order using pre-test history only."""
    def val(name):
        item = row.get(name)
        return "__UNKNOWN__" if item is None or pd.isna(item) or str(item) == "" else str(item)
    fmt, gender, comp, venue = val("format"), val("gender"), val("competition"), val("venue")
    bat, bowl = val("batting_team"), val("bowling_team")
    inns, cp = str(int(row["innings"])), str(int(row["checkpoint"]))
    candidates = [
        ("exact", [fmt, gender, comp, venue, bat, bowl, inns, cp], "exact_competition_venue_batting_bowling"),
        ("cross_competition", [fmt, gender, venue, bat, bowl, inns, cp], "venue_batting_bowling_across_competitions"),
        ("venue_batting_team", [fmt, gender, venue, bat, inns, cp], "venue_and_batting_team"),
        ("venue_bowling_team", [fmt, gender, venue, bowl, inns, cp], "venue_and_bowling_team"),
        ("venue", [fmt, gender, venue, inns, cp], "venue_across_teams"),
        ("team_matchup", [fmt, gender, bat, bowl, inns, cp], "team_matchup_across_venues"),
        ("batting_team", [fmt, gender, bat, inns, cp], "batting_team_across_venues"),
        ("bowling_team", [fmt, gender, bowl, inns, cp], "bowling_team_across_venues"),
        ("competition", [fmt, gender, comp, inns, cp], "competition_baseline"),
        ("format", [fmt, gender, inns, cp], "format_baseline"),
    ]
    mapping = profiles.get("venue_batting_bowling_scenarios", {})
    for level, parts, source in candidates:
        profile = mapping.get(level + ":" + "|".join(parts))
        if not profile or int(profile.get("sample_matches", 0)) < 3:
            continue
        metric = "target_ratio_q50" if int(row["innings"]) == 2 else "score_q50"
        if profile.get(metric) is not None and np.isfinite(float(profile[metric])):
            return profile, source
    return {}, "model_only_no_matching_history"


def _evaluate_scenario_forecasts(test_frame, model_predictions, profiles):
    replay = test_frame.reset_index(drop=True).copy()
    replay["actual"] = pd.to_numeric(replay["runs"], errors="coerce")
    replay["model"] = np.maximum(0.0, np.asarray(model_predictions, dtype=float))
    replay["scenario"] = np.nan
    replay["weight"] = 0.0
    replay["samples"] = 0
    replay["source"] = "model_only_no_matching_history"
    for index, row in replay.iterrows():
        profile, source = _scenario_profile_for_row(profiles, row)
        samples = int(profile.get("sample_matches", 0))
        if int(row["innings"]) == 2:
            target = pd.to_numeric(pd.Series([row.get("target")]), errors="coerce").iloc[0]
            ratio = profile.get("target_ratio_q50")
            scenario = float(ratio) * float(target) if pd.notna(target) and target > 0 and ratio is not None else np.nan
        else:
            median = profile.get("score_q50")
            scenario = float(median) if median is not None else np.nan
        weight = min(0.4, samples / (samples + 20.0)) if np.isfinite(scenario) and samples >= 3 else 0.0
        replay.at[index, "scenario"] = scenario
        replay.at[index, "weight"] = weight
        replay.at[index, "samples"] = samples
        replay.at[index, "source"] = source
    replay["blend"] = replay["weight"] * replay["scenario"].fillna(replay["model"]) + (1.0 - replay["weight"]) * replay["model"]
    replay = replay.loc[replay["actual"].notna()].copy()
    def mae(a, p):
        return float(np.mean(np.abs(np.asarray(a, dtype=float) - np.asarray(p, dtype=float))))
    ground_sources = {"exact_competition_venue_batting_bowling", "venue_batting_bowling_across_competitions",
                      "venue_and_batting_team", "venue_and_bowling_team", "venue_across_teams"}
    overall = {
        "test_states": int(len(replay)),
        "model_only_mae_runs": mae(replay["actual"], replay["model"]),
        "scenario_blended_mae_runs": mae(replay["actual"], replay["blend"]),
        "scenario_coverage_rate": float((replay["weight"] > 0).mean()) if len(replay) else 0.0,
        "ground_specific_states": int(replay["source"].isin(ground_sources).sum()),
        "scenario_source_counts": {str(k): int(v) for k, v in replay["source"].value_counts().items()},
    }
    by_ground = {}
    for keys, group in replay.groupby(["format", "gender", "venue", "innings", "checkpoint"], dropna=False):
        if group["match_id"].nunique() < 5:
            continue
        by_ground["|".join(str(v) for v in keys)] = {
            "matches": int(group["match_id"].nunique()), "states": int(len(group)),
            "model_only_mae_runs": mae(group["actual"], group["model"]),
            "scenario_blended_mae_runs": mae(group["actual"], group["blend"]),
            "ground_specific_scenario_rate": float(group["source"].isin(ground_sources).mean()),
            "scenario_source_counts": {str(k): int(v) for k, v in group["source"].value_counts().items()},
        }
    by_format = {}
    for fmt, group in replay.groupby("format", dropna=False):
        by_format[str(fmt)] = {
            "matches": int(group["match_id"].nunique()), "states": int(len(group)),
            "model_only_mae_runs": mae(group["actual"], group["model"]),
            "scenario_blended_mae_runs": mae(group["actual"], group["blend"]),
            "scenario_coverage_rate": float((group["weight"] > 0).mean()),
        }
    return {"overall": overall, "by_format": by_format, "by_ground_innings_checkpoint": by_ground}



def _evaluate_dynamic_scenario_forecasts(test_frame, model_remaining_predictions, profiles):
    """Replay future-checkpoint forecasts using only pre-holdout ground history."""
    replay = test_frame.reset_index(drop=True).copy()
    replay["actual_remaining"] = pd.to_numeric(replay["remaining_runs"], errors="coerce")
    replay["model_remaining"] = np.maximum(0.0, np.asarray(model_remaining_predictions, dtype=float))
    replay["scenario_remaining"] = np.nan
    replay["blend_remaining"] = replay["model_remaining"]
    replay["scenario_weight"] = 0.0
    replay["scenario_samples"] = 0
    replay["scenario_source"] = "model_only_no_matching_history"
    for index, row in replay.iterrows():
        lookup = row.to_dict()
        lookup["checkpoint"] = int(row["target_checkpoint"])
        profile, source = _scenario_profile_for_row(profiles, lookup)
        samples = int(profile.get("sample_matches", 0))
        innings = int(row["innings"])
        if innings == 2:
            target = pd.to_numeric(pd.Series([row.get("target")]), errors="coerce").iloc[0]
            ratio = profile.get("target_ratio_q50")
            total = float(ratio) * float(target) if pd.notna(target) and target > 0 and ratio is not None else np.nan
        else:
            median = profile.get("score_q50")
            total = float(median) if median is not None else np.nan
        current_runs = float(row.get("runs") or 0)
        remaining = max(0.0, total - current_runs) if np.isfinite(total) else np.nan
        weight = min(0.4, samples / (samples + 20.0)) if np.isfinite(remaining) and samples >= 3 else 0.0
        replay.at[index, "scenario_remaining"] = remaining
        replay.at[index, "scenario_weight"] = weight
        replay.at[index, "scenario_samples"] = samples
        replay.at[index, "scenario_source"] = source
        if weight:
            replay.at[index, "blend_remaining"] = weight * remaining + (1.0 - weight) * float(row["model_remaining"])
    replay = replay.loc[replay["actual_remaining"].notna()].copy()

    def mae(actual, predicted):
        return float(np.mean(np.abs(np.asarray(actual, dtype=float) - np.asarray(predicted, dtype=float)))) if len(actual) else None

    ground_sources = {"exact_competition_venue_batting_bowling",
                      "venue_batting_bowling_across_competitions",
                      "venue_and_batting_team", "venue_and_bowling_team", "venue_across_teams"}
    overall = {
        "test_transitions": int(len(replay)),
        "model_only_mae_remaining_runs": mae(replay["actual_remaining"], replay["model_remaining"]),
        "scenario_blended_mae_remaining_runs": mae(replay["actual_remaining"], replay["blend_remaining"]),
        "ground_specific_transition_rate": float(replay["scenario_source"].isin(ground_sources).mean()) if len(replay) else 0.0,
        "scenario_coverage_rate": float((replay["scenario_weight"] > 0).mean()) if len(replay) else 0.0,
        "scenario_source_counts": {str(k): int(v) for k, v in replay["scenario_source"].value_counts().items()},
    }
    by_ground = {}
    group_columns = ["format", "gender", "venue", "innings", "checkpoint", "target_checkpoint"]
    for keys, group in replay.groupby(group_columns, dropna=False):
        if group["match_id"].nunique() < 5:
            continue
        by_ground["|".join(str(v) for v in keys)] = {
            "matches": int(group["match_id"].nunique()),
            "transitions": int(len(group)),
            "model_only_mae_remaining_runs": mae(group["actual_remaining"], group["model_remaining"]),
            "scenario_blended_mae_remaining_runs": mae(group["actual_remaining"], group["blend_remaining"]),
            "ground_specific_transition_rate": float(group["scenario_source"].isin(ground_sources).mean()),
            "scenario_source_counts": {str(k): int(v) for k, v in group["scenario_source"].value_counts().items()},
        }
    return {"overall": overall, "by_ground_format_gender_innings_transition": by_ground}


def _historical_profiles_from_research(research):
    if research.get("model_type") != "checkpoint_scenario_research_only":
        raise RuntimeError("Unexpected research artifact type; refusing to export candidate")
    profiles = research.get("inference_profiles")
    if not isinstance(profiles, dict) or not isinstance(profiles.get("venue_batting_bowling_scenarios"), dict):
        raise RuntimeError("Research artifact is missing chronological venue/team/opponent scenario profiles; refusing a ground-blind export")
    return profiles


def _venue_ablation(px_test, feature_names, model, actual):
    indices = [i for i, name in enumerate(feature_names)
               if name.startswith(("cat|venue|", "cat|venue_competition|",
                                   "cat|venue_batting_team|", "cat|venue_bowling_team|",
                                   "cat|venue_matchup|"))]
    if not indices:
        raise RuntimeError("Projection model has no venue or venue-interaction features to ablate")
    without_venue = px_test.copy().tolil()
    without_venue[:, indices] = 0.0
    predictions = np.maximum(0.0, model.predict(without_venue.tocsr()))
    with_venue = np.maximum(0.0, model.predict(px_test))
    return {
        "venue_feature_count": int(len(indices)),
        "with_venue_mae_runs": float(np.mean(np.abs(actual - with_venue))),
        "venue_zeroed_mae_runs": float(np.mean(np.abs(actual - predictions))),
        "mae_improvement_from_venue": float(np.mean(np.abs(actual - predictions)) - np.mean(np.abs(actual - with_venue))),
    }


def _build_historical_record_profiles(frame):
    """Descriptive history only; these profiles are never model inputs."""
    innings = (frame.sort_values(["date", "match_id", "innings", "checkpoint"])
               .drop_duplicates(["match_id", "innings"]).copy())
    first = innings[pd.to_numeric(innings["innings"], errors="coerce").eq(1)].copy()
    first["score"] = pd.to_numeric(first["final_innings_runs"], errors="coerce")
    first["won"] = pd.to_numeric(first["batting_team_won"], errors="coerce")
    first = first.dropna(subset=["score", "won", "venue", "batting_team", "bowling_team"])
    first["score_band"] = (first["score"].astype(int) // 10) * 10

    def score_groups(source, columns):
        output = {}
        for keys, group in source.groupby(columns + ["score_band"], dropna=False):
            if not isinstance(keys, tuple):
                keys = (keys,)
            n = int(group["match_id"].nunique())
            wins = int(group.loc[group["won"].eq(1), "match_id"].nunique())
            losses = int(group.loc[group["won"].eq(0), "match_id"].nunique())
            decided = wins + losses
            if decided < 2:
                continue
            key = "|".join(str(v) for v in keys[:-1])
            band = int(keys[-1])
            output.setdefault(key, []).append({
                "score_from": band, "score_to": band + 9, "matches": decided,
                "defended": wins, "not_defended": losses,
                "defend_rate": round(100.0 * wins / decided, 1),
                "chase_rate": round(100.0 * losses / decided, 1),
                "first_date": pd.to_datetime(group["date"], errors="coerce").min().date().isoformat(),
                "last_date": pd.to_datetime(group["date"], errors="coerce").max().date().isoformat(),
            })
        for rows in output.values():
            rows.sort(key=lambda row: row["score_from"])
        return output

    both = innings.copy()
    both["won"] = pd.to_numeric(both["batting_team_won"], errors="coerce")
    h2h = {}
    for keys, group in both.groupby(["format", "gender", "batting_team", "bowling_team"], dropna=False):
        decided = int(group.loc[group["won"].isin([0, 1]), "match_id"].nunique())
        wins = int(group.loc[group["won"].eq(1), "match_id"].nunique())
        if decided >= 2:
            h2h["|".join(str(v) for v in keys)] = {
                "matches": decided, "wins": wins, "losses": decided - wins,
                "win_rate": round(100.0 * wins / decided, 1),
                "first_date": pd.to_datetime(group["date"], errors="coerce").min().date().isoformat(),
                "last_date": pd.to_datetime(group["date"], errors="coerce").max().date().isoformat(),
            }

    competition_h2h = {}
    for keys, group in both.groupby(["format", "gender", "competition", "batting_team", "bowling_team"], dropna=False):
        decided = int(group.loc[group["won"].isin([0, 1]), "match_id"].nunique())
        wins = int(group.loc[group["won"].eq(1), "match_id"].nunique())
        if decided >= 2:
            competition_h2h["|".join(str(v) for v in keys)] = {
                "matches": decided, "wins": wins, "losses": decided - wins,
                "win_rate": round(100.0 * wins / decided, 1),
                "first_date": pd.to_datetime(group["date"], errors="coerce").min().date().isoformat(),
                "last_date": pd.to_datetime(group["date"], errors="coerce").max().date().isoformat(),
            }

    states = frame.copy()
    states["runs_band"] = (pd.to_numeric(states["runs"], errors="coerce").fillna(0).astype(int) // 10) * 10
    checkpoint = {}
    columns = ["format", "gender", "competition", "venue", "batting_team", "bowling_team",
               "innings", "checkpoint", "wickets", "runs_band"]
    for keys, group in states.groupby(columns, dropna=False):
        decided = int(group.loc[pd.to_numeric(group["batting_team_won"], errors="coerce").isin([0, 1]), "match_id"].nunique())
        wins = int(group.loc[pd.to_numeric(group["batting_team_won"], errors="coerce").eq(1), "match_id"].nunique())
        if decided >= 2:
            checkpoint["|".join(str(v) for v in keys)] = {
                "matches": decided, "wins": wins, "losses": decided - wins,
                "win_rate": round(100.0 * wins / decided, 1),
                "runs_from": int(keys[-1]), "runs_to": int(keys[-1]) + 9,
                "wickets": int(keys[8]), "checkpoint": int(keys[7]), "innings": int(keys[6]),
                "first_date": pd.to_datetime(group["date"], errors="coerce").min().date().isoformat(),
                "last_date": pd.to_datetime(group["date"], errors="coerce").max().date().isoformat(),
            }
    return {
        "schema_version": 1, "score_band_width": 10, "checkpoint_run_band_width": 10,
        "minimum_matches": 2,
        "venue_score_bands": score_groups(first, ["format", "gender", "venue"]),
        "venue_team_score_bands": score_groups(first, ["format", "gender", "venue", "batting_team"]),
        "venue_matchup_score_bands": score_groups(first, ["format", "gender", "venue", "batting_team", "bowling_team"]),
        "competition_venue_score_bands": score_groups(first, ["format", "gender", "competition", "venue"]),
        "competition_venue_team_score_bands": score_groups(first, ["format", "gender", "competition", "venue", "batting_team"]),
        "competition_venue_matchup_score_bands": score_groups(first, ["format", "gender", "competition", "venue", "batting_team", "bowling_team"]),
        "head_to_head": h2h,
        "competition_head_to_head": competition_h2h, "checkpoint_states": checkpoint,
        "warning": "Descriptive historical records only; sparse samples are omitted and this data never changes AI probability.",
    }


def export_browser_model(states_path, research_artifact_path, output_path, coverage_path=None):
    frame = pd.DataFrame(json.loads(Path(states_path).read_text(encoding="utf-8")))
    frame["date"] = pd.to_datetime(frame["date"], errors="coerce")
    frame = frame.dropna(subset=["date", "match_id", "batting_team_won"]).copy()
    frame["batting_team_won"] = pd.to_numeric(frame["batting_team_won"], errors="coerce")
    frame = frame.dropna(subset=["batting_team_won"])
    frame["batting_team_won"] = frame["batting_team_won"].astype(int)
    research = joblib.load(research_artifact_path)
    historical_profiles = _historical_profiles_from_research(research)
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

    # Train a dynamic state -> future-checkpoint remaining-runs model.
    projection_frame = _projection_transition_rows(frame)
    if projection_frame.empty:
        raise RuntimeError("No valid within-innings score transitions were created")
    # The prior implementation stopped projection training at 2023-12-31 and
    # discarded the entire 2024 season. Keep 2025+ as a genuinely unseen holdout,
    # but train the projection on every completed match before that boundary.
    projection_train, projection_test = _projection_chronological_masks(projection_frame)
    projection_counts = {"train_transitions": int(projection_train.sum()),
                         "test_transitions": int(projection_test.sum()),
                         "first_innings_test_transitions": int((projection_test & pd.to_numeric(projection_frame["innings"], errors="coerce").eq(1)).sum()),
                         "second_innings_test_transitions": int((projection_test & pd.to_numeric(projection_frame["innings"], errors="coerce").eq(2)).sum())}
    if min(projection_counts.values()) < 500:
        raise RuntimeError(f"Insufficient chronological first/second innings transitions: {projection_counts}")
    projection_vectorizer = DictVectorizer(sparse=True, sort=True)
    px_train = projection_vectorizer.fit_transform(
        [_projection_row_dict(row) for row in projection_frame.loc[projection_train].to_dict("records")])
    px_test = projection_vectorizer.transform(
        [_projection_row_dict(row) for row in projection_frame.loc[projection_test].to_dict("records")])
    projection_names = projection_vectorizer.get_feature_names_out().tolist()
    projection_y_train = pd.to_numeric(projection_frame.loc[projection_train, "remaining_runs"], errors="coerce").to_numpy(float)
    projection_y_test = pd.to_numeric(projection_frame.loc[projection_test, "remaining_runs"], errors="coerce").to_numpy(float)
    projection_model = CatBoostRegressor(iterations=700, depth=7, learning_rate=0.035,
                                         loss_function="RMSE", eval_metric="MAE",
                                         l2_leaf_reg=6, random_seed=143, verbose=False,
                                         allow_writing_files=False, thread_count=-1)
    projection_model.fit(Pool(px_train, projection_y_train, feature_names=projection_names))
    projection_predictions = np.maximum(0.0, projection_model.predict(px_test))
    projection_errors = np.abs(projection_y_test - projection_predictions)
    projection_mae = float(np.mean(projection_errors))
    projection_rmse = float(np.sqrt(np.mean((projection_y_test - projection_predictions) ** 2)))
    projection_test_frame = projection_frame.loc[projection_test].reset_index(drop=True)
    venue_ablation_validation = _venue_ablation(
        px_test, projection_names, projection_model, projection_y_test
    )
    ground_scenario_validation = _evaluate_dynamic_scenario_forecasts(
        projection_test_frame, projection_predictions, historical_profiles
    )
    projection_by_innings = {}
    for innings_number in (1, 2):
        mask = pd.to_numeric(projection_test_frame["innings"], errors="coerce").eq(innings_number).to_numpy()
        if int(mask.sum()) == 0:
            raise RuntimeError(f"No chronological holdout transitions for innings {innings_number}")
        errors = projection_errors[mask]
        projection_by_innings[str(innings_number)] = {
            "test_transitions": int(mask.sum()),
            "mae_remaining_runs": float(np.mean(errors)),
            "rmse_remaining_runs": float(np.sqrt(np.mean(errors ** 2))),
        }
    with tempfile.TemporaryDirectory() as directory:
        projection_path = Path(directory) / "innings_score_projection.json"
        projection_model.save_model(str(projection_path), format="json")
        projection_json = json.loads(projection_path.read_text(encoding="utf-8"))
    projection_info = projection_json.get("features_info") or {}
    if projection_info.get("categorical_features") or projection_info.get("ctrs"):
        raise RuntimeError("Innings score projection export unexpectedly contains categorical CTR features")
    projection_sample = px_test[:min(128, px_test.shape[0])].toarray()
    expected_projection = projection_model.predict(px_test[:len(projection_sample)])
    json_projection = np.asarray([_json_raw_probability(projection_json, row) for row in projection_sample])
    projection_parity_error = float(np.max(np.abs(expected_projection - json_projection))) if len(projection_sample) else 0.0
    if projection_parity_error > 1e-8:
        raise RuntimeError(f"Innings score projection JSON parity failed: {projection_parity_error}")
    projection_vocab, projection_numeric_indices = {}, {}
    for feature, index in projection_vectorizer.vocabulary_.items():
        if feature.startswith("cat|"):
            _, name, value = feature.split("|", 2)
            projection_vocab.setdefault(name, {})[value] = int(index)
        elif feature.startswith("num|"):
            projection_numeric_indices[feature[4:]] = int(index)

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
    inference_profiles = dict(historical_profiles)
    inference_profiles["historical_records"] = _build_historical_record_profiles(
        frame.loc[frame["date"] < pd.Timestamp("2025-01-01")]
    )
    if coverage_path:
        coverage = json.loads(Path(coverage_path).read_text(encoding="utf-8"))
        inference_profiles["historical_records"]["player_patterns"] = coverage.get("player_patterns", [])
    report = {
        "model_type": "checkpoint_scenario_browser_numeric_v1",
        "features": {"count": len(names), "categorical_indices": vocab, "numeric_indices": numeric_indices},
        "model": model_json,
        "innings_score_projection": {
            "features": {"count": len(projection_names),
                         "categorical_indices": projection_vocab,
                         "numeric_indices": projection_numeric_indices},
            "model": projection_json,
            "validation": {"chronological_split": {"train_before": "2024-01-01",
                                                       "calibration": "2024 calendar year",
                                                       "test_from": "2025-01-01", **projection_counts},
                           "test_mae_remaining_runs": projection_mae,
                           "test_rmse_remaining_runs": projection_rmse,
                           "test_metrics_by_innings": projection_by_innings,
                           "dynamic_state_transition_validation": {"target": "remaining_runs", "current_state_features": ["runs", "wickets", "run_rate", "overs_remaining", "checkpoint"], "future_checkpoint_feature": "target_checkpoint"},
                           "venue_feature_ablation": venue_ablation_validation,
                           "ground_scenario_holdout_validation": ground_scenario_validation,
                           "historical_venue_batting_bowling_scenarios": int(len(historical_profiles.get("venue_batting_bowling_scenarios", {}))),
                           "json_parity_max_abs_error": projection_parity_error,
                           "test_transitions": int(len(projection_y_test))},
            "target_definition": "Additional runs from the supplied current checkpoint state to a later target checkpoint, using current runs, wickets, run rate, remaining overs and match context."
        },
        "calibrator": calibration_data,
        "inference_profiles": inference_profiles,
        "validation": {
            "chronological_split": {"train_before": "2024-01-01", "calibration": "2024 calendar year",
                                    "test_from": "2025-01-01", **counts},
            "test_metrics": _metrics(y_test, calibrated),
            "raw_json_parity_max_abs_error": max_raw_error,
            "test_states": int(len(y_test)),
        },
        "probability_semantics": "Calibrated batting-side match-win probability for the supplied completed-over checkpoint state.",
        "source_scope": "International ODI, International T20, verified Cricsheet-covered T20 leagues, and The Hundred (100-ball) as a separate format.",
        "adaptive_era_features": {
            "time_windows": ["3m", "6m", "9m", "12m", "2y", "3y", "5y"],
            "signals": ["team recent form", "competition-specific form", "format and competition scoring environment"],
            "weighting": "Learned by chronological CatBoost training and holdout evaluation; no hand-set historical-reputation weights.",
            "format_isolation": "Format and gender remain separate in every history key."
        },
    }
    Path(output_path).write_text(json.dumps(report, separators=(",", ":")), encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--research-artifact", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--coverage", default=None)
    args = parser.parse_args()
    result = export_browser_model(args.input, args.research_artifact, args.output, args.coverage)
    print("BROWSER_MODEL_VALIDATION=" + json.dumps(result["validation"], sort_keys=True))
    print("BROWSER_MODEL_FEATURES=" + str(result["features"]["count"]))


if __name__ == "__main__":
    main()
