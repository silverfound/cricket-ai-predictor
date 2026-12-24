"""Train isolated checkpoint models and hierarchical historical scenario fallbacks.

No production model/artifact is read or modified. All checkpoints from one match
remain in the same chronological partition because partitions are date-based.
Scenario profiles back off from exact venue/team/opponent history to team,
venue, competition and format history without mixing formats or genders.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from catboost import CatBoostClassifier, CatBoostRegressor
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, brier_score_loss, log_loss, mean_absolute_error

CATEGORICAL = ["format", "gender", "competition", "venue", "batting_team", "bowling_team", "season", "toss_decision"]
NUMERIC = [
    "batting_matches_3m",
    "bowling_matches_3m",
    "batting_comp_matches_3m",
    "bowling_comp_matches_3m",
    "batting_win_rate_3m",
    "batting_run_rate_3m",
    "batting_bowling_economy_3m",
    "batting_bowling_wickets_3m",
    "batting_death_run_rate_3m",
    "batting_wickets_lost_3m",
    "batting_comp_win_rate_3m",
    "batting_comp_run_rate_3m",
    "bowling_win_rate_3m",
    "bowling_run_rate_3m",
    "bowling_bowling_economy_3m",
    "bowling_bowling_wickets_3m",
    "bowling_death_run_rate_3m",
    "bowling_wickets_lost_3m",
    "bowling_comp_win_rate_3m",
    "bowling_comp_run_rate_3m",
    "competition_scoring_runs_3m",
    "competition_scoring_rate_3m",
    "format_scoring_runs_3m",
    "format_scoring_rate_3m",
    "batting_matches_6m",
    "bowling_matches_6m",
    "batting_comp_matches_6m",
    "bowling_comp_matches_6m",
    "batting_win_rate_6m",
    "batting_run_rate_6m",
    "batting_bowling_economy_6m",
    "batting_bowling_wickets_6m",
    "batting_death_run_rate_6m",
    "batting_wickets_lost_6m",
    "batting_comp_win_rate_6m",
    "batting_comp_run_rate_6m",
    "bowling_win_rate_6m",
    "bowling_run_rate_6m",
    "bowling_bowling_economy_6m",
    "bowling_bowling_wickets_6m",
    "bowling_death_run_rate_6m",
    "bowling_wickets_lost_6m",
    "bowling_comp_win_rate_6m",
    "bowling_comp_run_rate_6m",
    "competition_scoring_runs_6m",
    "competition_scoring_rate_6m",
    "format_scoring_runs_6m",
    "format_scoring_rate_6m",
    "batting_matches_9m",
    "bowling_matches_9m",
    "batting_comp_matches_9m",
    "bowling_comp_matches_9m",
    "batting_win_rate_9m",
    "batting_run_rate_9m",
    "batting_bowling_economy_9m",
    "batting_bowling_wickets_9m",
    "batting_death_run_rate_9m",
    "batting_wickets_lost_9m",
    "batting_comp_win_rate_9m",
    "batting_comp_run_rate_9m",
    "bowling_win_rate_9m",
    "bowling_run_rate_9m",
    "bowling_bowling_economy_9m",
    "bowling_bowling_wickets_9m",
    "bowling_death_run_rate_9m",
    "bowling_wickets_lost_9m",
    "bowling_comp_win_rate_9m",
    "bowling_comp_run_rate_9m",
    "competition_scoring_runs_9m",
    "competition_scoring_rate_9m",
    "format_scoring_runs_9m",
    "format_scoring_rate_9m",
    "batting_matches_12m",
    "bowling_matches_12m",
    "batting_comp_matches_12m",
    "bowling_comp_matches_12m",
    "batting_win_rate_12m",
    "batting_run_rate_12m",
    "batting_bowling_economy_12m",
    "batting_bowling_wickets_12m",
    "batting_death_run_rate_12m",
    "batting_wickets_lost_12m",
    "batting_comp_win_rate_12m",
    "batting_comp_run_rate_12m",
    "bowling_win_rate_12m",
    "bowling_run_rate_12m",
    "bowling_bowling_economy_12m",
    "bowling_bowling_wickets_12m",
    "bowling_death_run_rate_12m",
    "bowling_wickets_lost_12m",
    "bowling_comp_win_rate_12m",
    "bowling_comp_run_rate_12m",
    "competition_scoring_runs_12m",
    "competition_scoring_rate_12m",
    "format_scoring_runs_12m",
    "format_scoring_rate_12m",
    "batting_matches_2y",
    "bowling_matches_2y",
    "batting_comp_matches_2y",
    "bowling_comp_matches_2y",
    "batting_win_rate_2y",
    "batting_run_rate_2y",
    "batting_bowling_economy_2y",
    "batting_bowling_wickets_2y",
    "batting_death_run_rate_2y",
    "batting_wickets_lost_2y",
    "batting_comp_win_rate_2y",
    "batting_comp_run_rate_2y",
    "bowling_win_rate_2y",
    "bowling_run_rate_2y",
    "bowling_bowling_economy_2y",
    "bowling_bowling_wickets_2y",
    "bowling_death_run_rate_2y",
    "bowling_wickets_lost_2y",
    "bowling_comp_win_rate_2y",
    "bowling_comp_run_rate_2y",
    "competition_scoring_runs_2y",
    "competition_scoring_rate_2y",
    "format_scoring_runs_2y",
    "format_scoring_rate_2y",
    "batting_matches_3y",
    "bowling_matches_3y",
    "batting_comp_matches_3y",
    "bowling_comp_matches_3y",
    "batting_win_rate_3y",
    "batting_run_rate_3y",
    "batting_bowling_economy_3y",
    "batting_bowling_wickets_3y",
    "batting_death_run_rate_3y",
    "batting_wickets_lost_3y",
    "batting_comp_win_rate_3y",
    "batting_comp_run_rate_3y",
    "bowling_win_rate_3y",
    "bowling_run_rate_3y",
    "bowling_bowling_economy_3y",
    "bowling_bowling_wickets_3y",
    "bowling_death_run_rate_3y",
    "bowling_wickets_lost_3y",
    "bowling_comp_win_rate_3y",
    "bowling_comp_run_rate_3y",
    "competition_scoring_runs_3y",
    "competition_scoring_rate_3y",
    "format_scoring_runs_3y",
    "format_scoring_rate_3y",
    "batting_matches_5y",
    "bowling_matches_5y",
    "batting_comp_matches_5y",
    "bowling_comp_matches_5y",
    "batting_win_rate_5y",
    "batting_run_rate_5y",
    "batting_bowling_economy_5y",
    "batting_bowling_wickets_5y",
    "batting_death_run_rate_5y",
    "batting_wickets_lost_5y",
    "batting_comp_win_rate_5y",
    "batting_comp_run_rate_5y",
    "bowling_win_rate_5y",
    "bowling_run_rate_5y",
    "bowling_bowling_economy_5y",
    "bowling_bowling_wickets_5y",
    "bowling_death_run_rate_5y",
    "bowling_wickets_lost_5y",
    "bowling_comp_win_rate_5y",
    "bowling_comp_run_rate_5y",
    "competition_scoring_runs_5y",
    "competition_scoring_rate_5y",
    "format_scoring_runs_5y",
    "format_scoring_rate_5y",
    "innings", "checkpoint", "runs", "wickets", "run_rate", "overs_remaining",
    "target", "runs_required", "required_rate", "toss_winner_batting",
    "batting_elo", "bowling_elo", "batting_recent_win_rate_5",
    "batting_recent_win_rate_10", "batting_recent_runs_10",
    "batting_recent_wickets_lost_10", "batting_recent_run_rate_10",
    "batting_recent_powerplay_run_rate_10", "batting_recent_middle_run_rate_10",
    "batting_recent_death_run_rate_10", "bowling_recent_economy_10",
    "bowling_recent_wickets_10", "bowling_recent_dot_rate_10",
    "bowling_recent_death_wickets_10", "bowling_recent_death_run_rate_10",
    "batting_comp_recent_runs_10", "batting_comp_recent_run_rate_10",
    "bowling_comp_recent_economy_10", "bowling_comp_recent_wickets_10",
    "venue_first_innings_runs_avg_10", "venue_bat_first_win_rate_10",
    "matchup_win_rate_10",
    "batting_matches_12m", "bowling_matches_12m",
    "batting_comp_matches_12m", "bowling_comp_matches_12m",
    "batting_matches_3y", "bowling_matches_3y",
    "batting_comp_matches_3y", "bowling_comp_matches_3y",
    "batting_matches_5y", "bowling_matches_5y",
    "batting_comp_matches_5y", "bowling_comp_matches_5y",
    "batting_win_rate_12m",
    "batting_run_rate_12m",
    "batting_bowling_economy_12m",
    "batting_bowling_wickets_12m",
    "batting_death_run_rate_12m",
    "batting_wickets_lost_12m",
    "batting_comp_win_rate_12m",
    "batting_comp_run_rate_12m",
    "bowling_win_rate_12m",
    "bowling_run_rate_12m",
    "bowling_bowling_economy_12m",
    "bowling_bowling_wickets_12m",
    "bowling_death_run_rate_12m",
    "bowling_wickets_lost_12m",
    "bowling_comp_win_rate_12m",
    "bowling_comp_run_rate_12m",
    "competition_scoring_runs_12m",
    "competition_scoring_rate_12m",
    "format_scoring_runs_12m",
    "format_scoring_rate_12m",
    "batting_win_rate_3y",
    "batting_run_rate_3y",
    "batting_bowling_economy_3y",
    "batting_bowling_wickets_3y",
    "batting_death_run_rate_3y",
    "batting_wickets_lost_3y",
    "batting_comp_win_rate_3y",
    "batting_comp_run_rate_3y",
    "bowling_win_rate_3y",
    "bowling_run_rate_3y",
    "bowling_bowling_economy_3y",
    "bowling_bowling_wickets_3y",
    "bowling_death_run_rate_3y",
    "bowling_wickets_lost_3y",
    "bowling_comp_win_rate_3y",
    "bowling_comp_run_rate_3y",
    "competition_scoring_runs_3y",
    "competition_scoring_rate_3y",
    "format_scoring_runs_3y",
    "format_scoring_rate_3y",
    "batting_win_rate_5y",
    "batting_run_rate_5y",
    "batting_bowling_economy_5y",
    "batting_bowling_wickets_5y",
    "batting_death_run_rate_5y",
    "batting_wickets_lost_5y",
    "batting_comp_win_rate_5y",
    "batting_comp_run_rate_5y",
    "bowling_win_rate_5y",
    "bowling_run_rate_5y",
    "bowling_bowling_economy_5y",
    "bowling_bowling_wickets_5y",
    "bowling_death_run_rate_5y",
    "bowling_wickets_lost_5y",
    "bowling_comp_win_rate_5y",
    "bowling_comp_run_rate_5y",
    "competition_scoring_runs_5y",
    "competition_scoring_rate_5y",
    "format_scoring_runs_5y",
    "format_scoring_rate_5y",
]
TARGETS = ["batting_team_won", "future_runs", "future_wickets", "runs_to_next_checkpoint", "wickets_to_next_checkpoint"]


def _prepare(frame):
    result = frame.reindex(columns=CATEGORICAL + NUMERIC).copy()
    for col in CATEGORICAL:
        result[col] = result[col].fillna("__UNKNOWN__").astype(str)
    for col in NUMERIC:
        result[col] = pd.to_numeric(result[col], errors="coerce").fillna(-1.0)
    return result


def _logit(p):
    p = np.clip(np.asarray(p, dtype=float), 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p)).reshape(-1, 1)


def _calibrate(cal_raw, labels):
    if len(set(np.asarray(labels, dtype=int).tolist())) < 2:
        return None
    model = LogisticRegression(C=1e6, solver="lbfgs", random_state=42)
    model.fit(_logit(cal_raw), labels)
    return model


def _apply_calibration(model, raw):
    if model is None:
        return np.asarray(raw, dtype=float)
    return model.predict_proba(_logit(raw))[:, 1]


def _metrics(y, p):
    p = np.clip(np.asarray(p, dtype=float), 1e-6, 1 - 1e-6)
    y = np.asarray(y, dtype=int)
    return {
        "states": int(len(y)),
        "log_loss": float(log_loss(y, p, labels=[0, 1])),
        "brier_score": float(brier_score_loss(y, p)),
        "accuracy": float(accuracy_score(y, p >= 0.5)),
    }


def _elo_win_probability(frame):
    batting = pd.to_numeric(frame["batting_elo"], errors="coerce").fillna(1500.0).to_numpy(float)
    bowling = pd.to_numeric(frame["bowling_elo"], errors="coerce").fillna(1500.0).to_numpy(float)
    delta = np.clip((bowling - batting) / 400.0, -8.0, 8.0)
    return 1.0 / (1.0 + np.power(10.0, delta))


def _fit_classifier(train_x, train_y, cat_features, seed=42):
    model = CatBoostClassifier(
        iterations=500, depth=7, learning_rate=0.035, loss_function="Logloss",
        eval_metric="Logloss", l2_leaf_reg=6, random_seed=seed,
        verbose=False, allow_writing_files=False, thread_count=-1,
    )
    model.fit(train_x, train_y, cat_features=cat_features)
    return model


def _fit_regressor(train_x, train_y, cat_features, seed=42):
    model = CatBoostRegressor(
        iterations=500, depth=7, learning_rate=0.035, loss_function="MAE",
        eval_metric="MAE", l2_leaf_reg=6, random_seed=seed,
        verbose=False, allow_writing_files=False, thread_count=-1,
    )
    model.fit(train_x, train_y, cat_features=cat_features)
    return model




def _build_inference_profiles(frame):
    """Export sample-counted historical context profiles for isolated live inference."""
    numeric_profile_fields = [
    "batting_matches_3m",
    "bowling_matches_3m",
    "batting_comp_matches_3m",
    "bowling_comp_matches_3m",
    "batting_win_rate_3m",
    "batting_run_rate_3m",
    "batting_bowling_economy_3m",
    "batting_bowling_wickets_3m",
    "batting_death_run_rate_3m",
    "batting_wickets_lost_3m",
    "batting_comp_win_rate_3m",
    "batting_comp_run_rate_3m",
    "bowling_win_rate_3m",
    "bowling_run_rate_3m",
    "bowling_bowling_economy_3m",
    "bowling_bowling_wickets_3m",
    "bowling_death_run_rate_3m",
    "bowling_wickets_lost_3m",
    "bowling_comp_win_rate_3m",
    "bowling_comp_run_rate_3m",
    "competition_scoring_runs_3m",
    "competition_scoring_rate_3m",
    "format_scoring_runs_3m",
    "format_scoring_rate_3m",
    "batting_matches_6m",
    "bowling_matches_6m",
    "batting_comp_matches_6m",
    "bowling_comp_matches_6m",
    "batting_win_rate_6m",
    "batting_run_rate_6m",
    "batting_bowling_economy_6m",
    "batting_bowling_wickets_6m",
    "batting_death_run_rate_6m",
    "batting_wickets_lost_6m",
    "batting_comp_win_rate_6m",
    "batting_comp_run_rate_6m",
    "bowling_win_rate_6m",
    "bowling_run_rate_6m",
    "bowling_bowling_economy_6m",
    "bowling_bowling_wickets_6m",
    "bowling_death_run_rate_6m",
    "bowling_wickets_lost_6m",
    "bowling_comp_win_rate_6m",
    "bowling_comp_run_rate_6m",
    "competition_scoring_runs_6m",
    "competition_scoring_rate_6m",
    "format_scoring_runs_6m",
    "format_scoring_rate_6m",
    "batting_matches_9m",
    "bowling_matches_9m",
    "batting_comp_matches_9m",
    "bowling_comp_matches_9m",
    "batting_win_rate_9m",
    "batting_run_rate_9m",
    "batting_bowling_economy_9m",
    "batting_bowling_wickets_9m",
    "batting_death_run_rate_9m",
    "batting_wickets_lost_9m",
    "batting_comp_win_rate_9m",
    "batting_comp_run_rate_9m",
    "bowling_win_rate_9m",
    "bowling_run_rate_9m",
    "bowling_bowling_economy_9m",
    "bowling_bowling_wickets_9m",
    "bowling_death_run_rate_9m",
    "bowling_wickets_lost_9m",
    "bowling_comp_win_rate_9m",
    "bowling_comp_run_rate_9m",
    "competition_scoring_runs_9m",
    "competition_scoring_rate_9m",
    "format_scoring_runs_9m",
    "format_scoring_rate_9m",
    "batting_matches_12m",
    "bowling_matches_12m",
    "batting_comp_matches_12m",
    "bowling_comp_matches_12m",
    "batting_win_rate_12m",
    "batting_run_rate_12m",
    "batting_bowling_economy_12m",
    "batting_bowling_wickets_12m",
    "batting_death_run_rate_12m",
    "batting_wickets_lost_12m",
    "batting_comp_win_rate_12m",
    "batting_comp_run_rate_12m",
    "bowling_win_rate_12m",
    "bowling_run_rate_12m",
    "bowling_bowling_economy_12m",
    "bowling_bowling_wickets_12m",
    "bowling_death_run_rate_12m",
    "bowling_wickets_lost_12m",
    "bowling_comp_win_rate_12m",
    "bowling_comp_run_rate_12m",
    "competition_scoring_runs_12m",
    "competition_scoring_rate_12m",
    "format_scoring_runs_12m",
    "format_scoring_rate_12m",
    "batting_matches_2y",
    "bowling_matches_2y",
    "batting_comp_matches_2y",
    "bowling_comp_matches_2y",
    "batting_win_rate_2y",
    "batting_run_rate_2y",
    "batting_bowling_economy_2y",
    "batting_bowling_wickets_2y",
    "batting_death_run_rate_2y",
    "batting_wickets_lost_2y",
    "batting_comp_win_rate_2y",
    "batting_comp_run_rate_2y",
    "bowling_win_rate_2y",
    "bowling_run_rate_2y",
    "bowling_bowling_economy_2y",
    "bowling_bowling_wickets_2y",
    "bowling_death_run_rate_2y",
    "bowling_wickets_lost_2y",
    "bowling_comp_win_rate_2y",
    "bowling_comp_run_rate_2y",
    "competition_scoring_runs_2y",
    "competition_scoring_rate_2y",
    "format_scoring_runs_2y",
    "format_scoring_rate_2y",
    "batting_matches_3y",
    "bowling_matches_3y",
    "batting_comp_matches_3y",
    "bowling_comp_matches_3y",
    "batting_win_rate_3y",
    "batting_run_rate_3y",
    "batting_bowling_economy_3y",
    "batting_bowling_wickets_3y",
    "batting_death_run_rate_3y",
    "batting_wickets_lost_3y",
    "batting_comp_win_rate_3y",
    "batting_comp_run_rate_3y",
    "bowling_win_rate_3y",
    "bowling_run_rate_3y",
    "bowling_bowling_economy_3y",
    "bowling_bowling_wickets_3y",
    "bowling_death_run_rate_3y",
    "bowling_wickets_lost_3y",
    "bowling_comp_win_rate_3y",
    "bowling_comp_run_rate_3y",
    "competition_scoring_runs_3y",
    "competition_scoring_rate_3y",
    "format_scoring_runs_3y",
    "format_scoring_rate_3y",
    "batting_matches_5y",
    "bowling_matches_5y",
    "batting_comp_matches_5y",
    "bowling_comp_matches_5y",
    "batting_win_rate_5y",
    "batting_run_rate_5y",
    "batting_bowling_economy_5y",
    "batting_bowling_wickets_5y",
    "batting_death_run_rate_5y",
    "batting_wickets_lost_5y",
    "batting_comp_win_rate_5y",
    "batting_comp_run_rate_5y",
    "bowling_win_rate_5y",
    "bowling_run_rate_5y",
    "bowling_bowling_economy_5y",
    "bowling_bowling_wickets_5y",
    "bowling_death_run_rate_5y",
    "bowling_wickets_lost_5y",
    "bowling_comp_win_rate_5y",
    "bowling_comp_run_rate_5y",
    "competition_scoring_runs_5y",
    "competition_scoring_rate_5y",
    "format_scoring_runs_5y",
    "format_scoring_rate_5y",
        "batting_elo", "batting_recent_win_rate_5", "batting_recent_win_rate_10",
        "batting_recent_runs_10", "batting_recent_wickets_lost_10",
        "batting_recent_run_rate_10", "batting_recent_powerplay_run_rate_10",
        "batting_recent_middle_run_rate_10", "batting_recent_death_run_rate_10",
        "batting_comp_recent_runs_10", "batting_comp_recent_run_rate_10",
        "bowling_elo", "bowling_recent_economy_10", "bowling_recent_wickets_10",
        "bowling_recent_dot_rate_10", "bowling_recent_death_wickets_10",
        "bowling_recent_death_run_rate_10", "bowling_comp_recent_economy_10",
        "bowling_comp_recent_wickets_10", "venue_first_innings_runs_avg_10",
        "venue_bat_first_win_rate_10", "matchup_win_rate_10",
            "batting_matches_12m", "bowling_matches_12m",
            "batting_comp_matches_12m", "bowling_comp_matches_12m",
            "batting_matches_3y", "bowling_matches_3y",
            "batting_comp_matches_3y", "bowling_comp_matches_3y",
            "batting_matches_5y", "bowling_matches_5y",
            "batting_comp_matches_5y", "bowling_comp_matches_5y",
        "batting_win_rate_12m",
        "batting_run_rate_12m",
        "batting_bowling_economy_12m",
        "batting_bowling_wickets_12m",
        "batting_death_run_rate_12m",
        "batting_wickets_lost_12m",
        "batting_comp_win_rate_12m",
        "batting_comp_run_rate_12m",
        "bowling_win_rate_12m",
        "bowling_run_rate_12m",
        "bowling_bowling_economy_12m",
        "bowling_bowling_wickets_12m",
        "bowling_death_run_rate_12m",
        "bowling_wickets_lost_12m",
        "bowling_comp_win_rate_12m",
        "bowling_comp_run_rate_12m",
        "competition_scoring_runs_12m",
        "competition_scoring_rate_12m",
        "format_scoring_runs_12m",
        "format_scoring_rate_12m",
        "batting_win_rate_3y",
        "batting_run_rate_3y",
        "batting_bowling_economy_3y",
        "batting_bowling_wickets_3y",
        "batting_death_run_rate_3y",
        "batting_wickets_lost_3y",
        "batting_comp_win_rate_3y",
        "batting_comp_run_rate_3y",
        "bowling_win_rate_3y",
        "bowling_run_rate_3y",
        "bowling_bowling_economy_3y",
        "bowling_bowling_wickets_3y",
        "bowling_death_run_rate_3y",
        "bowling_wickets_lost_3y",
        "bowling_comp_win_rate_3y",
        "bowling_comp_run_rate_3y",
        "competition_scoring_runs_3y",
        "competition_scoring_rate_3y",
        "format_scoring_runs_3y",
        "format_scoring_rate_3y",
        "batting_win_rate_5y",
        "batting_run_rate_5y",
        "batting_bowling_economy_5y",
        "batting_bowling_wickets_5y",
        "batting_death_run_rate_5y",
        "batting_wickets_lost_5y",
        "batting_comp_win_rate_5y",
        "batting_comp_run_rate_5y",
        "bowling_win_rate_5y",
        "bowling_run_rate_5y",
        "bowling_bowling_economy_5y",
        "bowling_bowling_wickets_5y",
        "bowling_death_run_rate_5y",
        "bowling_wickets_lost_5y",
        "bowling_comp_win_rate_5y",
        "bowling_comp_run_rate_5y",
        "competition_scoring_runs_5y",
        "competition_scoring_rate_5y",
        "format_scoring_runs_5y",
        "format_scoring_rate_5y",
    ]

    def make_map(group_columns, selected_fields, mode="latest"):
        result = {}
        for key, group in frame.groupby(group_columns, dropna=False, sort=False):
            key = key if isinstance(key, tuple) else (key,)
            key_text = "|".join(str(value if pd.notna(value) else "__UNKNOWN__") for value in key)
            ordered = group.sort_values("date")
            row = ordered.iloc[-1] if mode == "latest" else ordered[selected_fields].median(numeric_only=True)
            profile = {"sample_matches": int(group["match_id"].nunique())}
            for field in selected_fields:
                value = row.get(field)
                if value is not None and pd.notna(value):
                    profile[field] = float(value)
            result[key_text] = profile
        return result

    batting_fields = [x for x in numeric_profile_fields if x.startswith("batting_")]
    bowling_fields = [x for x in numeric_profile_fields if x.startswith("bowling_")]
    venue_fields = [x for x in numeric_profile_fields if x.startswith("venue_")]
    matchup_fields = ["matchup_win_rate_10"]
    competition_fields = [
    "batting_matches_3m",
    "bowling_matches_3m",
    "batting_comp_matches_3m",
    "bowling_comp_matches_3m",
    "batting_win_rate_3m",
    "batting_run_rate_3m",
    "batting_bowling_economy_3m",
    "batting_bowling_wickets_3m",
    "batting_death_run_rate_3m",
    "batting_wickets_lost_3m",
    "batting_comp_win_rate_3m",
    "batting_comp_run_rate_3m",
    "bowling_win_rate_3m",
    "bowling_run_rate_3m",
    "bowling_bowling_economy_3m",
    "bowling_bowling_wickets_3m",
    "bowling_death_run_rate_3m",
    "bowling_wickets_lost_3m",
    "bowling_comp_win_rate_3m",
    "bowling_comp_run_rate_3m",
    "competition_scoring_runs_3m",
    "competition_scoring_rate_3m",
    "format_scoring_runs_3m",
    "format_scoring_rate_3m",
    "batting_matches_6m",
    "bowling_matches_6m",
    "batting_comp_matches_6m",
    "bowling_comp_matches_6m",
    "batting_win_rate_6m",
    "batting_run_rate_6m",
    "batting_bowling_economy_6m",
    "batting_bowling_wickets_6m",
    "batting_death_run_rate_6m",
    "batting_wickets_lost_6m",
    "batting_comp_win_rate_6m",
    "batting_comp_run_rate_6m",
    "bowling_win_rate_6m",
    "bowling_run_rate_6m",
    "bowling_bowling_economy_6m",
    "bowling_bowling_wickets_6m",
    "bowling_death_run_rate_6m",
    "bowling_wickets_lost_6m",
    "bowling_comp_win_rate_6m",
    "bowling_comp_run_rate_6m",
    "competition_scoring_runs_6m",
    "competition_scoring_rate_6m",
    "format_scoring_runs_6m",
    "format_scoring_rate_6m",
    "batting_matches_9m",
    "bowling_matches_9m",
    "batting_comp_matches_9m",
    "bowling_comp_matches_9m",
    "batting_win_rate_9m",
    "batting_run_rate_9m",
    "batting_bowling_economy_9m",
    "batting_bowling_wickets_9m",
    "batting_death_run_rate_9m",
    "batting_wickets_lost_9m",
    "batting_comp_win_rate_9m",
    "batting_comp_run_rate_9m",
    "bowling_win_rate_9m",
    "bowling_run_rate_9m",
    "bowling_bowling_economy_9m",
    "bowling_bowling_wickets_9m",
    "bowling_death_run_rate_9m",
    "bowling_wickets_lost_9m",
    "bowling_comp_win_rate_9m",
    "bowling_comp_run_rate_9m",
    "competition_scoring_runs_9m",
    "competition_scoring_rate_9m",
    "format_scoring_runs_9m",
    "format_scoring_rate_9m",
    "batting_matches_12m",
    "bowling_matches_12m",
    "batting_comp_matches_12m",
    "bowling_comp_matches_12m",
    "batting_win_rate_12m",
    "batting_run_rate_12m",
    "batting_bowling_economy_12m",
    "batting_bowling_wickets_12m",
    "batting_death_run_rate_12m",
    "batting_wickets_lost_12m",
    "batting_comp_win_rate_12m",
    "batting_comp_run_rate_12m",
    "bowling_win_rate_12m",
    "bowling_run_rate_12m",
    "bowling_bowling_economy_12m",
    "bowling_bowling_wickets_12m",
    "bowling_death_run_rate_12m",
    "bowling_wickets_lost_12m",
    "bowling_comp_win_rate_12m",
    "bowling_comp_run_rate_12m",
    "competition_scoring_runs_12m",
    "competition_scoring_rate_12m",
    "format_scoring_runs_12m",
    "format_scoring_rate_12m",
    "batting_matches_2y",
    "bowling_matches_2y",
    "batting_comp_matches_2y",
    "bowling_comp_matches_2y",
    "batting_win_rate_2y",
    "batting_run_rate_2y",
    "batting_bowling_economy_2y",
    "batting_bowling_wickets_2y",
    "batting_death_run_rate_2y",
    "batting_wickets_lost_2y",
    "batting_comp_win_rate_2y",
    "batting_comp_run_rate_2y",
    "bowling_win_rate_2y",
    "bowling_run_rate_2y",
    "bowling_bowling_economy_2y",
    "bowling_bowling_wickets_2y",
    "bowling_death_run_rate_2y",
    "bowling_wickets_lost_2y",
    "bowling_comp_win_rate_2y",
    "bowling_comp_run_rate_2y",
    "competition_scoring_runs_2y",
    "competition_scoring_rate_2y",
    "format_scoring_runs_2y",
    "format_scoring_rate_2y",
    "batting_matches_3y",
    "bowling_matches_3y",
    "batting_comp_matches_3y",
    "bowling_comp_matches_3y",
    "batting_win_rate_3y",
    "batting_run_rate_3y",
    "batting_bowling_economy_3y",
    "batting_bowling_wickets_3y",
    "batting_death_run_rate_3y",
    "batting_wickets_lost_3y",
    "batting_comp_win_rate_3y",
    "batting_comp_run_rate_3y",
    "bowling_win_rate_3y",
    "bowling_run_rate_3y",
    "bowling_bowling_economy_3y",
    "bowling_bowling_wickets_3y",
    "bowling_death_run_rate_3y",
    "bowling_wickets_lost_3y",
    "bowling_comp_win_rate_3y",
    "bowling_comp_run_rate_3y",
    "competition_scoring_runs_3y",
    "competition_scoring_rate_3y",
    "format_scoring_runs_3y",
    "format_scoring_rate_3y",
    "batting_matches_5y",
    "bowling_matches_5y",
    "batting_comp_matches_5y",
    "bowling_comp_matches_5y",
    "batting_win_rate_5y",
    "batting_run_rate_5y",
    "batting_bowling_economy_5y",
    "batting_bowling_wickets_5y",
    "batting_death_run_rate_5y",
    "batting_wickets_lost_5y",
    "batting_comp_win_rate_5y",
    "batting_comp_run_rate_5y",
    "bowling_win_rate_5y",
    "bowling_run_rate_5y",
    "bowling_bowling_economy_5y",
    "bowling_bowling_wickets_5y",
    "bowling_death_run_rate_5y",
    "bowling_wickets_lost_5y",
    "bowling_comp_win_rate_5y",
    "bowling_comp_run_rate_5y",
    "competition_scoring_runs_5y",
    "competition_scoring_rate_5y",
    "format_scoring_runs_5y",
    "format_scoring_rate_5y",
        "batting_recent_win_rate_5", "batting_recent_win_rate_10",
        "batting_recent_runs_10", "batting_recent_wickets_lost_10",
        "batting_recent_run_rate_10", "batting_recent_powerplay_run_rate_10",
        "batting_recent_middle_run_rate_10", "batting_recent_death_run_rate_10",
        "bowling_recent_economy_10", "bowling_recent_wickets_10",
        "bowling_recent_dot_rate_10", "bowling_recent_death_wickets_10",
        "bowling_recent_death_run_rate_10", "venue_first_innings_runs_avg_10",
        "venue_bat_first_win_rate_10",
        "batting_matches_12m", "bowling_matches_12m", "batting_comp_matches_12m", "bowling_comp_matches_12m",
        "batting_win_rate_12m",
        "batting_run_rate_12m",
        "batting_bowling_economy_12m",
        "batting_bowling_wickets_12m",
        "batting_death_run_rate_12m",
        "batting_wickets_lost_12m",
        "batting_comp_win_rate_12m",
        "batting_comp_run_rate_12m",
        "bowling_win_rate_12m",
        "bowling_run_rate_12m",
        "bowling_bowling_economy_12m",
        "bowling_bowling_wickets_12m",
        "bowling_death_run_rate_12m",
        "bowling_wickets_lost_12m",
        "bowling_comp_win_rate_12m",
        "bowling_comp_run_rate_12m",
        "competition_scoring_runs_12m",
        "competition_scoring_rate_12m",
        "format_scoring_runs_12m",
        "format_scoring_rate_12m",
        "batting_matches_3y", "bowling_matches_3y", "batting_comp_matches_3y", "bowling_comp_matches_3y",
        "batting_win_rate_3y",
        "batting_run_rate_3y",
        "batting_bowling_economy_3y",
        "batting_bowling_wickets_3y",
        "batting_death_run_rate_3y",
        "batting_wickets_lost_3y",
        "batting_comp_win_rate_3y",
        "batting_comp_run_rate_3y",
        "bowling_win_rate_3y",
        "bowling_run_rate_3y",
        "bowling_bowling_economy_3y",
        "bowling_bowling_wickets_3y",
        "bowling_death_run_rate_3y",
        "bowling_wickets_lost_3y",
        "bowling_comp_win_rate_3y",
        "bowling_comp_run_rate_3y",
        "competition_scoring_runs_3y",
        "competition_scoring_rate_3y",
        "format_scoring_runs_3y",
        "format_scoring_rate_3y",
        "batting_matches_5y", "bowling_matches_5y", "batting_comp_matches_5y", "bowling_comp_matches_5y",
        "batting_win_rate_5y",
        "batting_run_rate_5y",
        "batting_bowling_economy_5y",
        "batting_bowling_wickets_5y",
        "batting_death_run_rate_5y",
        "batting_wickets_lost_5y",
        "batting_comp_win_rate_5y",
        "batting_comp_run_rate_5y",
        "bowling_win_rate_5y",
        "bowling_run_rate_5y",
        "bowling_bowling_economy_5y",
        "bowling_bowling_wickets_5y",
        "bowling_death_run_rate_5y",
        "bowling_wickets_lost_5y",
        "bowling_comp_win_rate_5y",
        "bowling_comp_run_rate_5y",
        "competition_scoring_runs_5y",
        "competition_scoring_rate_5y",
        "format_scoring_runs_5y",
        "format_scoring_rate_5y",
    ]
    scenario_bands = {}
    band_frame = frame.copy()
    band_frame["runs"] = pd.to_numeric(band_frame["runs"], errors="coerce")
    band_frame["target"] = pd.to_numeric(band_frame["target"], errors="coerce")
    # Hierarchical scenario profiles. Every fallback remains isolated by
    # format and gender; ODI, T20I and each league's T20 history never mix.
    # The browser runtime prefers the most specific available profile.
    scenario_profiles = {}
    scenario_groupings = [
        (["format", "gender", "competition", "venue", "batting_team", "bowling_team", "innings", "checkpoint"], "exact"),
        (["format", "gender", "venue", "batting_team", "bowling_team", "innings", "checkpoint"], "cross_competition"),
        (["format", "gender", "venue", "batting_team", "innings", "checkpoint"], "venue_batting_team"),
        (["format", "gender", "venue", "bowling_team", "innings", "checkpoint"], "venue_bowling_team"),
        (["format", "gender", "batting_team", "bowling_team", "innings", "checkpoint"], "team_matchup"),
        (["format", "gender", "batting_team", "innings", "checkpoint"], "batting_team"),
        (["format", "gender", "bowling_team", "innings", "checkpoint"], "bowling_team"),
        (["format", "gender", "venue", "innings", "checkpoint"], "venue"),
        (["format", "gender", "competition", "innings", "checkpoint"], "competition"),
        (["format", "gender", "innings", "checkpoint"], "format"),
    ]
    for columns, level in scenario_groupings:
        for key, group in band_frame.groupby(columns, dropna=False, sort=False):
            key = key if isinstance(key, tuple) else (key,)
            parts = []
            for column, value in zip(columns, key):
                if pd.isna(value):
                    parts.append("__UNKNOWN__")
                elif column in {"innings", "checkpoint"}:
                    parts.append(str(int(value)))
                else:
                    parts.append(str(value))
            unique_matches = int(group["match_id"].nunique())
            if unique_matches < 3:
                continue
            runs = group["runs"].dropna()
            if runs.empty:
                continue
            record = {
                "sample_matches": unique_matches,
                "score_q20": float(runs.quantile(0.20)),
                "score_q50": float(runs.quantile(0.50)),
                "score_q80": float(runs.quantile(0.80)),
            }
            chase = group.loc[(group["innings"] == 2) & (group["target"] > 0)]
            ratios = (chase["runs"] / chase["target"]).replace([np.inf, -np.inf], np.nan).dropna()
            if not ratios.empty:
                record.update({
                    "target_ratio_q20": float(ratios.quantile(0.20)),
                    "target_ratio_q50": float(ratios.quantile(0.50)),
                    "target_ratio_q80": float(ratios.quantile(0.80)),
                })
            scenario_profiles[f"{level}:" + "|".join(parts)] = record

    band_groups = [
        (["format", "gender", "competition", "innings", "checkpoint", "wickets"], "competition"),
        (["format", "gender", "innings", "checkpoint", "wickets"], "format"),
    ]
    for columns, level in band_groups:
        for key, group in band_frame.groupby(columns, dropna=False, sort=False):
            key = key if isinstance(key, tuple) else (key,)
            key_parts = []
            for column, value in zip(columns, key):
                if pd.isna(value):
                    key_parts.append("__UNKNOWN__")
                elif column in {"innings", "checkpoint", "wickets"}:
                    key_parts.append(str(int(value)))
                else:
                    key_parts.append(str(value))
            key_text = "|".join(key_parts)
            if int(group["match_id"].nunique()) < 8:
                continue
            runs = group["runs"].dropna()
            if runs.empty:
                continue
            record = {
                "sample_matches": int(group["match_id"].nunique()),
                "score_q20": float(runs.quantile(0.20)),
                "score_q50": float(runs.quantile(0.50)),
                "score_q80": float(runs.quantile(0.80)),
            }
            chase = group.loc[(group["innings"] == 2) & (group["target"] > 0)].copy()
            if not chase.empty:
                ratios = (chase["runs"] / chase["target"]).replace([np.inf, -np.inf], np.nan).dropna()
                if not ratios.empty:
                    record.update({
                        "target_ratio_q20": float(ratios.quantile(0.20)),
                        "target_ratio_q50": float(ratios.quantile(0.50)),
                        "target_ratio_q80": float(ratios.quantile(0.80)),
                    })
            scenario_bands[f"{level}:{key_text}"] = record

    return {
        "batting": make_map(["format", "gender", "competition", "batting_team"], batting_fields),
        "bowling": make_map(["format", "gender", "competition", "bowling_team"], bowling_fields),
        "venue": make_map(["format", "gender", "competition", "venue"], venue_fields),
        "matchup": make_map(["format", "gender", "competition", "batting_team", "bowling_team"], matchup_fields),
        "competition": make_map(["format", "gender", "competition"], competition_fields),
        "format": make_map(["format", "gender"], competition_fields),
        "scenario_bands": scenario_bands,
        "venue_batting_bowling_scenarios": scenario_profiles,
        "scenario_profile_schema_version": 2,
        "profile_schema_version": 2,
        "profile_fields": numeric_profile_fields,
    }


def train_and_evaluate(states, model_path, report_path):
    frame = pd.DataFrame(states)
    if frame.empty:
        raise RuntimeError("No checkpoint states were produced.")
    frame["date"] = pd.to_datetime(frame["date"], errors="coerce")
    frame = frame.dropna(subset=["date", "match_id", "batting_team_won"]).copy()
    frame["future_runs"] = (pd.to_numeric(frame["final_innings_runs"]) - pd.to_numeric(frame["runs"])).clip(lower=0)
    frame["runs_to_next_checkpoint"] = pd.to_numeric(frame["runs_to_next_checkpoint"]).clip(lower=0)
    frame["wickets_to_next_checkpoint"] = pd.to_numeric(frame["wickets_to_next_checkpoint"]).clip(lower=0, upper=10)
    frame["future_wickets"] = (
        pd.to_numeric(frame["final_innings_wickets"]) - pd.to_numeric(frame["wickets"])
    ).clip(lower=0, upper=10)
    frame["batting_team_won"] = frame["batting_team_won"].astype(int)
    train = frame["date"] < pd.Timestamp("2024-01-01")
    calibration = (frame["date"] >= pd.Timestamp("2024-01-01")) & (frame["date"] < pd.Timestamp("2025-01-01"))
    test = frame["date"] >= pd.Timestamp("2025-01-01")
    counts = {"train_states": int(train.sum()), "calibration_states": int(calibration.sum()), "test_states": int(test.sum())}
    if min(counts.values()) < 1000:
        raise RuntimeError(f"Insufficient chronological checkpoint states: {counts}")
    train_x, cal_x, test_x = (_prepare(frame.loc[mask]) for mask in (train, calibration, test))
    cat_features = list(range(len(CATEGORICAL)))
    labels = frame["batting_team_won"].to_numpy(dtype=int)
    train_idx, cal_idx, test_idx = (np.flatnonzero(mask.to_numpy()) for mask in (train, calibration, test))

    # Full-context model: team, opponent, venue, competition, season and toss.
    full = _fit_classifier(train_x, labels[train_idx], cat_features)
    full_cal_raw = full.predict_proba(cal_x)[:, 1]
    full_test_raw = full.predict_proba(test_x)[:, 1]
    calibrator = _calibrate(full_cal_raw, labels[cal_idx])
    full_test = _apply_calibration(calibrator, full_test_raw)

    # Context-light baseline uses only game state and format, for a fair comparator.
    baseline_columns = ["format", "innings", "checkpoint", "runs", "wickets", "run_rate",
                        "overs_remaining", "target", "runs_required", "required_rate"]
    baseline_x = frame[baseline_columns].copy()
    for col in ("format",):
        baseline_x[col] = baseline_x[col].fillna("__UNKNOWN__").astype(str)
    for col in baseline_columns:
        if col != "format":
            baseline_x[col] = pd.to_numeric(baseline_x[col], errors="coerce").fillna(-1.0)
    baseline_cat = [0]
    base_model = _fit_classifier(
        baseline_x.loc[train].reset_index(drop=True), labels[train_idx], baseline_cat, seed=43
    )
    base_cal = base_model.predict_proba(baseline_x.loc[calibration])[:, 1]
    base_test_raw = base_model.predict_proba(baseline_x.loc[test])[:, 1]
    base_calibrator = _calibrate(base_cal, labels[cal_idx])
    base_test = _apply_calibration(base_calibrator, base_test_raw)

    # Conditional future trajectory heads predict remaining runs and wickets.
    future_runs_model = _fit_regressor(train_x, frame.loc[train, "future_runs"].to_numpy(float), cat_features, seed=44)
    future_wickets_model = _fit_regressor(train_x, frame.loc[train, "future_wickets"].to_numpy(float), cat_features, seed=45)
    next_runs_model = _fit_regressor(train_x, frame.loc[train, "runs_to_next_checkpoint"].to_numpy(float), cat_features, seed=46)
    next_wickets_model = _fit_regressor(train_x, frame.loc[train, "wickets_to_next_checkpoint"].to_numpy(float), cat_features, seed=47)
    pred_runs = np.maximum(0, future_runs_model.predict(test_x))
    pred_wickets = np.clip(future_wickets_model.predict(test_x), 0, 10)
    pred_next_runs = np.maximum(0, next_runs_model.predict(test_x))
    pred_next_wickets = np.clip(next_wickets_model.predict(test_x), 0, 10)

    test_frame = frame.loc[test].reset_index(drop=True)
    y_test = labels[test_idx]
    elo_test = _elo_win_probability(test_frame)

    # Expose the latest historical Elo points for each supported team/competition
    # context. These are ratings from the training history, not win probabilities.
    latest_ratings = {}
    for row in frame.to_dict("records"):
        rating_date = str(row.get("date").date()) if pd.notna(row.get("date")) else ""
        for team, points in (
            (row.get("batting_team"), row.get("batting_elo")),
            (row.get("bowling_team"), row.get("bowling_elo")),
        ):
            if not team or points is None or pd.isna(points):
                continue
            key = (row.get("format"), row.get("gender"), row.get("competition"), team)
            if key not in latest_ratings or rating_date > latest_ratings[key]["as_of_date"]:
                latest_ratings[key] = {
                    "format": row.get("format"), "gender": row.get("gender"),
                    "competition": row.get("competition"), "team": team,
                    "elo_points": float(points), "as_of_date": rating_date,
                    "rating_scope": "format_and_gender_history",
                }
    team_elo_ratings = [
        latest_ratings[key] for key in sorted(latest_ratings)
    ]
    segment_report = {}
    for (fmt, innings, checkpoint), group in test_frame.groupby(["format", "innings", "checkpoint"]):
        mask = (
            test_frame["format"].eq(fmt)
            & test_frame["innings"].eq(innings)
            & test_frame["checkpoint"].eq(checkpoint)
        ).to_numpy()
        if int(mask.sum()) < 30:
            continue
        segment_report[f"{fmt}|innings{innings}|over{checkpoint}"] = {
            "elo_rating": _metrics(y_test[mask], elo_test[mask]),
            "state_only_baseline": _metrics(y_test[mask], base_test[mask]),
            "team_context_model": _metrics(y_test[mask], full_test[mask]),
            "future_runs_mae": float(mean_absolute_error(
                test_frame.loc[mask, "future_runs"], pred_runs[mask]
            )),
            "next_checkpoint_runs_mae": float(mean_absolute_error(
                test_frame.loc[mask, "runs_to_next_checkpoint"], pred_next_runs[mask]
            )),
            "next_checkpoint_wickets_mae": float(mean_absolute_error(
                test_frame.loc[mask, "wickets_to_next_checkpoint"], pred_next_wickets[mask]
            )),
            "future_wickets_mae": float(mean_absolute_error(
                test_frame.loc[mask, "future_wickets"], pred_wickets[mask]
            )),
        }

    competition_segment_report = {}
    for (fmt, competition, innings, checkpoint), group in test_frame.groupby(
        ["format", "competition", "innings", "checkpoint"]
    ):
        mask = (
            test_frame["format"].eq(fmt)
            & test_frame["competition"].eq(competition)
            & test_frame["innings"].eq(innings)
            & test_frame["checkpoint"].eq(checkpoint)
        ).to_numpy()
        if int(mask.sum()) < 30:
            continue
        competition_segment_report[
            f"{fmt}|{competition}|innings{innings}|over{checkpoint}"
        ] = {
            "elo_rating": _metrics(y_test[mask], elo_test[mask]),
            "state_only_baseline": _metrics(y_test[mask], base_test[mask]),
            "team_context_model": _metrics(y_test[mask], full_test[mask]),
        }

    artifacts = {
        "model_type": "checkpoint_scenario_research_only",
        "categorical_features": CATEGORICAL,
        "numeric_features": NUMERIC,
        "classifier": full,
        "win_probability_calibrator": calibrator,
        "future_runs_regressor": future_runs_model,
        "future_wickets_regressor": future_wickets_model,
        "next_checkpoint_runs_regressor": next_runs_model,
        "next_checkpoint_wickets_regressor": next_wickets_model,
        "baseline_classifier": base_model,
        "baseline_calibrator": base_calibrator,
        "target_definition": "batting_team_won; probability is batting-side win probability at the selected innings checkpoint",
        "production_ready": False,
        "inference_profiles": _build_inference_profiles(frame),
        "validation_summary": {
            "test_states": int(len(y_test)),
            "overall": _metrics(y_test, full_test),
            "state_only_baseline": _metrics(y_test, base_test),
            "elo_implied": _metrics(y_test, elo_test),
            "checkpoint_segments": segment_report,
            "competition_checkpoint_segments": competition_segment_report,
        },
    }
    joblib.dump(artifacts, model_path)
    report = {
        "scope": "International ODI, International T20, and Cricsheet-covered existing T20 leagues only",
        "chronological_split": {
            "train_before": "2024-01-01", "calibration": "2024 calendar year",
            "test_from": "2025-01-01", **counts,
            "match_grouped_by_date": True,
        },
        "elo_rating_test": _metrics(y_test, elo_test),
        "team_elo_ratings": team_elo_ratings,
        "state_only_baseline_test": _metrics(y_test, base_test),
        "team_context_test": _metrics(y_test, full_test),
        "production_model_comparison": {
            "status": "not_replayed",
            "reason": "Faithful historical production predictions are not present in this research dataset; the frozen production model is not substituted with a retrained proxy.",
        },
        "probability_semantics": {
            "elo_rating": "team_elo_ratings contains the latest historical Elo points per supported team/competition context; the Elo metric is the Elo-implied batting-side win probability. Elo points are scoped by format and gender history.",
            "team_context_model": "Calibrated batting-side match-win probability at the checkpoint.",
            "model_performance": "Accuracy, log loss and Brier score are historical test-set metrics, not match-specific win probabilities.",
        },
        "future_runs_mae": float(mean_absolute_error(test_frame["future_runs"], pred_runs)),
        "future_wickets_mae": float(mean_absolute_error(test_frame["future_wickets"], pred_wickets)),
        "next_checkpoint_runs_mae": float(mean_absolute_error(test_frame["runs_to_next_checkpoint"], pred_next_runs)),
        "next_checkpoint_wickets_mae": float(mean_absolute_error(test_frame["wickets_to_next_checkpoint"], pred_next_wickets)),
        "checkpoint_segments": segment_report,
        "competition_checkpoint_segments": competition_segment_report,
        "calibration_available": calibrator is not None,
        "production_ready": False,
        "limitations": [
            "No production integration; offline research artifact only.",
            "Team/opponent/venue categories require sample-count backoff at inference.",
            "This first pass predicts batting-side match win, next-checkpoint progression, and remaining innings runs/wickets; it does not yet provide calibrated quantile distributions.",
            "Rain/DLS, abandoned, super-over and incomplete matches require explicit abstention policy before any live use.",
        ],
    }
    Path(report_path).write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default="/tmp/checkpoint_states.json")
    parser.add_argument("--model", default="/tmp/checkpoint_scenario_candidate.joblib")
    parser.add_argument("--report", default="/tmp/checkpoint_scenario_report.json")
    args = parser.parse_args()
    states = json.loads(Path(args.input).read_text(encoding="utf-8"))
    report = train_and_evaluate(states, args.model, args.report)
    print("CHECKPOINT_SCENARIO_REPORT=" + args.report)
    print("CHECKPOINT_SCENARIO_ELO=" + json.dumps(report["elo_rating_test"], sort_keys=True))
    print("CHECKPOINT_SCENARIO_BASELINE=" + json.dumps(report["state_only_baseline_test"], sort_keys=True))
    print("CHECKPOINT_SCENARIO_CONTEXT=" + json.dumps(report["team_context_test"], sort_keys=True))


if __name__ == "__main__":
    main()
