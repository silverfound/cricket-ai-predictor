"""Runtime inference for the separate checkpoint scenario model.

The user's original Colab-trained model is not imported, loaded, or modified here.
This module consumes only the independently trained checkpoint candidate artifact.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

try:
    from scripts.team_identity import canonical_team_name
except ModuleNotFoundError as exc:
    if exc.name != "scripts":
        raise
    from team_identity import canonical_team_name

T20_CHECKPOINTS = (6, 10, 15, 20)
HUNDRED_CHECKPOINTS = (5, 10, 15, 20)
ODI_CHECKPOINTS = (10, 20, 30, 40, 50)
SUPPORTED_LEAGUE_LABELS = {
    "big bash league": "Big Bash League",
    "women's big bash league": "Women's Big Bash League",
    "bangladesh premier league": "Bangladesh Premier League",
    "caribbean premier league": "Caribbean Premier League",
    "women's caribbean premier league": "Women's Caribbean Premier League",
    "indian premier league": "Indian Premier League",
    "international league t20": "International League T20",
    "lanka premier league": "Lanka Premier League",
    "major league cricket": "Major League Cricket",
    "nepal premier league": "Nepal Premier League",
    "pakistan super league": "Pakistan Super League",
    "sa20": "SA20",
    "women's premier league": "Women's Premier League",
    "t20 blaze": "T20 Blaze",
    "charlotte edwards cup": "Charlotte Edwards Cup",
    "fairbreak invitational tournament": "FairBreak Invitational Tournament",
    "women's super smash": "Women's Super Smash",
    "women's t20 blast": "Women's T20 Blast",
    "women's t20 challenge": "Women's T20 Challenge",
    "wsl": "Women's Cricket Super League",
    "women's cricket super league": "Women's Cricket Super League",
}
SUPPORTED_LEAGUES = set(SUPPORTED_LEAGUE_LABELS)
SUPPORTED_LEAGUE_ALIASES = {
    "bbl": "Big Bash League", "wbbl": "Women's Big Bash League",
    "wbb": "Women's Big Bash League", "bpl": "Bangladesh Premier League",
    "cpl": "Caribbean Premier League", "wcpl": "Women's Caribbean Premier League",
    "ipl": "Indian Premier League", "ilt20": "International League T20",
    "lpl": "Lanka Premier League", "mlc": "Major League Cricket",
    "npl": "Nepal Premier League", "psl": "Pakistan Super League",
    "wpl": "Women's Premier League",
    "blaze": "T20 Blaze", "charlotte edwards cup": "Charlotte Edwards Cup",
    "fairbreak": "FairBreak Invitational Tournament", "women's super smash": "Women's Super Smash",
    "women's t20 blast": "Women's T20 Blast", "women's t20 challenge": "Women's T20 Challenge",
}
PROFILE_NUMERIC = [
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
    "batting_elo",
    "bowling_elo",
    "batting_recent_win_rate_5",
    "batting_recent_win_rate_10",
    "batting_recent_runs_10",
    "batting_recent_wickets_lost_10",
    "batting_recent_run_rate_10",
    "batting_recent_powerplay_run_rate_10",
    "batting_recent_middle_run_rate_10",
    "batting_recent_death_run_rate_10",
    "bowling_recent_economy_10",
    "bowling_recent_wickets_10",
    "bowling_recent_dot_rate_10",
    "bowling_recent_death_wickets_10",
    "bowling_recent_death_run_rate_10",
    "batting_comp_recent_runs_10",
    "batting_comp_recent_run_rate_10",
    "bowling_comp_recent_economy_10",
    "bowling_comp_recent_wickets_10",
    "venue_first_innings_runs_avg_10",
    "venue_bat_first_win_rate_10",
    "matchup_win_rate_10",
]
DYNAMIC_NUMERIC = [
    "innings", "checkpoint", "runs", "wickets", "run_rate",
    "overs_remaining", "target", "runs_required", "required_rate",
    "toss_winner_batting",
]
CATEGORICAL = [
    "format", "gender", "competition", "venue", "batting_team",
    "bowling_team", "season", "toss_decision",
]


def load_checkpoint_model(path, report_path=None):
    if not path or not Path(path).is_file():
        return None
    artifact = joblib.load(path)
    required = ("classifier", "win_probability_calibrator", "inference_profiles")
    if artifact.get("model_type") != "checkpoint_scenario_research_only":
        raise ValueError("Checkpoint artifact has an unexpected model type")
    if any(key not in artifact for key in required):
        raise ValueError("Checkpoint artifact is missing runtime inference metadata")
    if report_path and Path(report_path).is_file():
        report = json.loads(Path(report_path).read_text(encoding="utf-8"))
        artifact["validation_summary"] = {
            "test_states": int((report.get("chronological_split") or {}).get("test_states", 0)),
            "overall": report.get("team_context_test") or {},
            "state_only_baseline": report.get("state_only_baseline_test") or {},
            "elo_implied": report.get("elo_rating_test") or {},
            "checkpoint_segments": report.get("checkpoint_segments") or {},
            "competition_checkpoint_segments": report.get("competition_checkpoint_segments") or {},
        }
    return artifact


def _key(*parts):
    return "|".join(str(value if value not in (None, "") else "__UNKNOWN__") for value in parts)


def _profile(artifact, group, exact_key, fallback_key=None, minimum=8):
    profiles = artifact["inference_profiles"]
    item = profiles.get(group, {}).get(exact_key)
    if item and int(item.get("sample_matches", 0)) >= minimum:
        return item, "team/opponent/venue"
    if fallback_key:
        item = profiles.get("competition", {}).get(fallback_key)
        if item and int(item.get("sample_matches", 0)) >= minimum:
            return item, "competition"
    fmt_key = fallback_key.rsplit("|", 1)[0] if fallback_key else None
    if fmt_key:
        item = profiles.get("format", {}).get(fmt_key)
        if item and int(item.get("sample_matches", 0)) >= minimum:
            return item, "format"
    return {}, "insufficient-history"


INTERNATIONAL_TEAM_NAMES = {
    "afghanistan", "australia", "bangladesh", "canada", "england",
    "hong kong", "india", "ireland", "italy", "kenya", "malaysia",
    "namibia", "nepal", "netherlands", "new zealand", "nigeria",
    "oman", "pakistan", "papua new guinea", "scotland", "singapore",
    "south africa", "sri lanka", "thailand", "uganda",
    "united arab emirates", "united states of america", "united states",
    "west indies", "zimbabwe", "jersey", "germany", "tanzania",
    "rwanda", "botswana", "malawi", "vanuatu", "fiji", "bermuda",
    "cayman islands", "guernsey", "isle of man", "kuwait", "qatar",
    "samoa", "vanuatu", "mozambique", "philippines", "brazil",
}


def _is_international_team(value):
    """Recognize senior national sides, keeping domestic franchises out of T20I."""
    tokens = str(value or "").casefold().replace("'", "").split()
    tokens = [token for token in tokens if token not in {"women", "woman", "men", "male", "female"}]
    return " ".join(tokens) in INTERNATIONAL_TEAM_NAMES


def _fixture_scope(match):
    fmt_raw = str(match.get("format_str") or match.get("match_type") or "").casefold()
    competition = str(
        (match.get("competition") or {}).get("title")
        or (match.get("competition") or {}).get("name")
        or match.get("competition_name")
        or (match.get("league") or {}).get("name")
        or (match.get("tournament") or {}).get("name")
        or ""
    ).strip()
    comp_key = competition.casefold()
    if "odi" in fmt_raw or "one day" in fmt_raw or "50 over" in fmt_raw:
        gender_raw = " ".join([
            str(match.get("gender") or ""),
            str((match.get("teama") or {}).get("name") or ""),
            str((match.get("teamb") or {}).get("name") or ""),
            str(match.get("team1") or ""), str(match.get("team2") or ""),
        ]).casefold()
        gender = "female" if "female" in gender_raw or "women" in gender_raw or "women" in comp_key else "male"
        team_names = [
            (match.get("teama") or {}).get("name") or match.get("team1") or "",
            (match.get("teamb") or {}).get("name") or match.get("team2") or "",
        ]
        is_international = (
            len(team_names) == 2 and all(_is_international_team(name) for name in team_names)
        ) or any(token in comp_key for token in ("international", "world cup", "icc", "asia cup", "championship"))
        return ("ODI", "International ODI", gender) if is_international else (None, competition, gender)
    if "the hundred" in comp_key or "hundred" in fmt_raw:
        gender = " ".join([
            str(match.get("gender") or ""),
            str((match.get("teama") or {}).get("name") or ""),
            str((match.get("teamb") or {}).get("name") or ""),
            str(match.get("team1") or ""), str(match.get("team2") or ""),
        ]).casefold()
        gender = "female" if "female" in gender or "women" in gender or "women" in comp_key else "male"
        return "THE_HUNDRED", "The Hundred", gender
    if "t20" in fmt_raw or "twenty" in fmt_raw or "20 over" in fmt_raw:
        gender_raw = " ".join([
            str(match.get("gender") or ""),
            str((match.get("teama") or {}).get("name") or ""),
            str((match.get("teamb") or {}).get("name") or ""),
            str(match.get("team1") or ""), str(match.get("team2") or ""),
        ]).casefold()
        women_only = any(name in comp_key for name in (
            "t20 blaze", "charlotte edwards cup", "fairbreak",
            "women's cricket super league",
        ))
        gender = "female" if women_only or "female" in gender_raw or "women" in gender_raw or "women" in comp_key else "male"
        league = next((name for name in SUPPORTED_LEAGUES if name in comp_key), None)
        alias = next((label for token, label in SUPPORTED_LEAGUE_ALIASES.items()
                      if re.search(r"(?<![a-z0-9])" + re.escape(token) + r"(?![a-z0-9])", comp_key)), None)
        if league or alias:
            competition = SUPPORTED_LEAGUE_LABELS[league] if league else alias
            return "T20_LEAGUE", competition, gender
        team_names = [
            (match.get("teama") or {}).get("name") or match.get("team1") or "",
            (match.get("teamb") or {}).get("name") or match.get("team2") or "",
        ]
        is_international = (
            len(team_names) == 2 and all(_is_international_team(name) for name in team_names)
        ) or any(token in comp_key for token in ("international", "world cup", "icc", "asia cup"))
        if is_international:
            return "T20I", "International T20", gender
    return None, competition, "male"


def _team_name(value):
    raw = re.sub(r"\s+", " ", str(value or "").strip())
    return canonical_team_name(raw) or raw


def _probability(artifact, row):
    frame = pd.DataFrame([row], columns=CATEGORICAL + DYNAMIC_NUMERIC + PROFILE_NUMERIC)
    for name in CATEGORICAL:
        frame[name] = frame[name].fillna("__UNKNOWN__").astype(str)
    for name in DYNAMIC_NUMERIC + PROFILE_NUMERIC:
        frame[name] = pd.to_numeric(frame[name], errors="coerce").fillna(-1.0)
    model = artifact["classifier"]
    model_features = list(artifact.get("categorical_features", [])) + list(artifact.get("numeric_features", []))
    # The trained schema order is categorical fields followed by numeric fields.
    frame = frame.reindex(columns=model_features)
    raw = float(np.asarray(model.predict_proba(frame), dtype=float)[:, 1][0])
    calibrator = artifact.get("win_probability_calibrator")
    if calibrator is not None:
        raw = float(calibrator.predict_proba(np.log(np.clip(raw, 1e-6, 1-1e-6) / np.clip(1-raw, 1e-6, 1)).reshape(1, 1))[:, 1][0])
    return float(np.clip(raw, 0.0, 1.0))


def predict_checkpoint_state(artifact, *, fmt, gender, competition, venue,
                             batting_team, bowling_team, season, toss_decision,
                             toss_winner, innings, checkpoint, runs, wickets, target=0):
    checkpoints = HUNDRED_CHECKPOINTS if fmt == "THE_HUNDRED" else (T20_CHECKPOINTS if fmt in {"T20", "T20I", "T20_LEAGUE"} else ODI_CHECKPOINTS)
    if int(checkpoint) not in checkpoints:
        return None
    total_overs = 50 if fmt == "ODI" else 20
    overs_remaining = max(0.0, total_overs - float(checkpoint))
    target = float(target or 0)
    runs_required = max(0.0, target - float(runs)) if int(innings) == 2 and target else 0.0
    required_rate = (runs_required / overs_remaining) if overs_remaining > 0 and int(innings) == 2 and target else 0.0
    profiles = artifact["inference_profiles"]
    base = (fmt, gender, competition)
    batting_key = _key(*base, batting_team)
    bowling_key = _key(*base, bowling_team)
    venue_key = _key(*base, venue)
    matchup_key = _key(*base, batting_team, bowling_team)
    comp_key = _key(*base)
    batting, batting_level = _profile(artifact, "batting", batting_key, comp_key, minimum=8)
    bowling, bowling_level = _profile(artifact, "bowling", bowling_key, comp_key, minimum=8)
    venue_profile, venue_level = _profile(artifact, "venue", venue_key, comp_key, minimum=8)
    matchup, matchup_level = _profile(artifact, "matchup", matchup_key, comp_key, minimum=8)
    fallback = profiles.get("competition", {}).get(comp_key) or profiles.get("format", {}).get(_key(fmt, gender)) or {}
    row = {
        "format": fmt, "gender": gender, "competition": competition,
        "venue": venue, "batting_team": batting_team, "bowling_team": bowling_team,
        "season": str(season or datetime.now(timezone.utc).year),
        "toss_decision": toss_decision or "__UNKNOWN__",
        "innings": int(innings), "checkpoint": int(checkpoint), "runs": float(runs),
        "wickets": float(wickets), "run_rate": float(runs) / float(checkpoint) if checkpoint else 0.0,
        "overs_remaining": overs_remaining, "target": target if int(innings) == 2 and target else 0.0,
        "runs_required": runs_required, "required_rate": required_rate,
        "toss_winner_batting": int(bool(toss_winner and batting_team.casefold() == toss_winner.casefold())),
    }
    for name in PROFILE_NUMERIC:
        row[name] = -1.0
    for source in (fallback, batting, bowling, venue_profile, matchup):
        for name in PROFILE_NUMERIC:
            if name in source:
                row[name] = float(source[name])
    if "batting_elo" not in batting:
        row["batting_elo"] = 1500.0
    if "bowling_elo" not in bowling:
        row["bowling_elo"] = 1500.0
    probability = _probability(artifact, row)
    batting_elo = float(row.get("batting_elo", 1500.0))
    bowling_elo = float(row.get("bowling_elo", 1500.0))
    elo_probability = 1.0 / (1.0 + 10.0 ** max(-8.0, min(8.0, (bowling_elo - batting_elo) / 400.0)))
    validation = artifact.get("validation_summary") or {}
    validation_key = f"{fmt}|{competition}|innings{int(innings)}|over{int(checkpoint)}"
    validation_metrics = (validation.get("competition_checkpoint_segments") or {}).get(validation_key)
    validation_scope = "competition/checkpoint" if validation_metrics is not None else "format/checkpoint"
    if validation_metrics is None:
        validation_metrics = (validation.get("checkpoint_segments") or {}).get(
            f"{fmt}|innings{int(innings)}|over{int(checkpoint)}"
        )
    if validation_metrics is None:
        validation_scope = "not enough historical test samples"
    profile_sample_min = min(
        int(batting.get("sample_matches", 0)),
        int(bowling.get("sample_matches", 0)),
        int(venue_profile.get("sample_matches", 0)),
    )
    if "insufficient-history" in {batting_level, bowling_level, venue_level}:
        history_confidence = "limited"
    elif profile_sample_min >= 30 and all(
        level == "team/opponent/venue" for level in (batting_level, bowling_level, venue_level)
    ):
        history_confidence = "strong"
    else:
        history_confidence = "moderate"
    result = {
        "batting_team": batting_team, "bowling_team": bowling_team,
        "batting_team_elo": round(batting_elo, 1),
        "bowling_team_elo": round(bowling_elo, 1),
        "elo_batting_probability": round(elo_probability * 100, 2),
        "elo_bowling_probability": round((1 - elo_probability) * 100, 2),
        "validation_metrics": validation_metrics,
        "validation_scope": validation_scope,
        "batting_team_probability": round(probability * 100, 2),
        "bowling_team_probability": round((1 - probability) * 100, 2),
        "innings": int(innings), "checkpoint": int(checkpoint),
        "runs": int(runs), "wickets": int(wickets),
        "current_run_rate": round(float(runs) / float(checkpoint), 2) if checkpoint else 0.0,
        "overs_remaining": round(overs_remaining, 1),
        "target": int(target) if target else None,
        "required_rate": round(required_rate, 2) if target else None,
        "confidence": history_confidence,
        "history_backoff": {
            "batting": batting_level, "bowling": bowling_level,
            "venue": venue_level, "matchup": matchup_level,
            "sample_matches": {
                "batting": int(batting.get("sample_matches", 0)),
                "bowling": int(bowling.get("sample_matches", 0)),
                "venue": int(venue_profile.get("sample_matches", 0)),
                "matchup": int(matchup.get("sample_matches", 0)),
            },
        },
        "model": "checkpoint-scenario-v1",
    }
    for name, field in (("future_runs_regressor", "expected_remaining_runs"),
                        ("future_wickets_regressor", "expected_remaining_wickets"),
                        ("next_checkpoint_runs_regressor", "expected_next_checkpoint_runs"),
                        ("next_checkpoint_wickets_regressor", "expected_next_checkpoint_wickets")):
        regressor = artifact.get(name)
        if regressor is not None:
            frame = pd.DataFrame([row], columns=CATEGORICAL + DYNAMIC_NUMERIC + PROFILE_NUMERIC)
            for col in CATEGORICAL:
                frame[col] = frame[col].fillna("__UNKNOWN__").astype(str)
            for col in DYNAMIC_NUMERIC + PROFILE_NUMERIC:
                frame[col] = pd.to_numeric(frame[col], errors="coerce").fillna(-1.0)
            frame = frame.reindex(columns=list(artifact.get("categorical_features", [])) + list(artifact.get("numeric_features", [])))
            value = float(regressor.predict(frame)[0])
            result[field] = round(max(0.0, value), 1)
    return result


def _overs(value):
    if value is None:
        return None
    text = str(value).strip().lower().replace("overs", "").replace("ov", "").strip()
    match = re.search(r"(\d+)(?:\.(\d+))?", text)
    if not match:
        return None
    whole = int(match.group(1))
    balls = int(match.group(2) or 0)
    if balls >= 6:
        return None
    return float(whole) + balls / 6.0


def _score_parts(value):
    if isinstance(value, (int, float)):
        return int(value), None
    text = str(value or "")
    match = re.search(r"(\d+)\s*/\s*(\d+)", text)
    return (int(match.group(1)), int(match.group(2))) if match else (None, None)


def _scorecard_records(match):
    records = []
    roots = [match.get("scorecard"), match.get("score"), match.get("live_score"),
             match.get("current_score")]
    def visit(node, inherited_innings=None):
        if isinstance(node, list):
            for item in node:
                visit(item, inherited_innings)
            return
        if not isinstance(node, dict):
            return
        innings_value = node.get("innings_number", node.get("inning_number", node.get("innings", node.get("inning", inherited_innings))))
        if isinstance(innings_value, str):
            m = re.search(r"(?:innings?\s*)?(1|2)", innings_value, re.I)
            innings_value = int(m.group(1)) if m else inherited_innings
        try:
            innings_number = int(innings_value) if innings_value is not None else inherited_innings
        except (TypeError, ValueError):
            innings_number = inherited_innings
        team = node.get("batting_team") or node.get("team_name") or node.get("team") or node.get("battingTeam")
        if isinstance(team, dict):
            team = team.get("name") or team.get("team_name")
        runs = node.get("runs", node.get("total_runs", node.get("total", node.get("score"))))
        wickets = node.get("wickets", node.get("wickets_lost", node.get("wkts", node.get("w"))))
        if isinstance(runs, str):
            parsed_runs, parsed_wickets = _score_parts(runs)
            if parsed_runs is not None:
                runs = parsed_runs
                if wickets is None:
                    wickets = parsed_wickets
        overs = node.get("overs", node.get("overs_completed", node.get("overs_str", node.get("o"))))
        if overs is None and isinstance(node.get("score"), str):
            score_overs = re.search(r"\((\d+(?:\.\d+)?)\s*(?:ov|overs)", node["score"], re.I)
            if score_overs:
                overs = score_overs.group(1)
        if runs is not None and wickets is not None and overs is not None and team:
            try:
                ov = _overs(overs)
                if ov is not None:
                    records.append({
                        "team": str(team), "runs": int(float(runs)),
                        "wickets": int(float(wickets)), "overs": ov,
                        "innings": innings_number,
                    })
            except (TypeError, ValueError):
                pass
        for key, child in node.items():
            if isinstance(child, (dict, list)):
                child_innings = innings_number
                lowered_key = str(key).casefold()
                if lowered_key in {"1st innings", "innings 1", "first innings", "1st"}:
                    child_innings = 1
                elif lowered_key in {"2nd innings", "innings 2", "second innings", "2nd"}:
                    child_innings = 2
                if lowered_key == "innings" and isinstance(child, list):
                    for index, item in enumerate(child):
                        visit(item, index + 1 if index < 2 else None)
                else:
                    visit(child, child_innings)
    for root in roots:
        visit(root)
    innings_root = match.get("innings")
    if isinstance(innings_root, list):
        for index, item in enumerate(innings_root):
            visit(item, index + 1 if index < 2 else None)
    else:
        visit(innings_root)
    # De-duplicate identical nested scorecard records.
    unique = {}
    for row in records:
        key = (row["team"], row["runs"], row["wickets"], row["overs"], row["innings"])
        unique[key] = row
    return list(unique.values())


def _unsupported_match_reason(match):
    metadata = match.get("provider_metadata") or {}
    flags = (
        "is_dls", "dls", "revised_target", "target_revised",
        "is_super_over", "super_over", "rain_affected",
        "overs_reduced", "shortened_innings", "is_abandoned",
    )
    for key in flags:
        value = match.get(key, metadata.get(key))
        if value is True or value == 1 or str(value).strip().casefold() in {"true", "yes", "1"}:
            return "DLS, revised, shortened, abandoned, or super-over match conditions are not validated."
    status_text = " ".join(str(match.get(key) or "") for key in (
        "status", "status_note", "status_str", "result", "result_text"
    ))
    if re.search(r"\b(dls|duckworth|super\s+over|revised\s+target|rain[- ]reduced|overs[- ]reduced|abandoned|no\s+result|cancelled|canceled)\b", status_text, re.I):
        return "DLS, revised, shortened, abandoned, or super-over match conditions are not validated."
    return ""


def _actual_toss(match):
    pred = match.get("ai_prediction") or {}
    toss = pred.get("actual_toss") or match.get("toss") or {}
    if not isinstance(toss, dict):
        return None, None
    winner = toss.get("winner") or toss.get("toss_winner")
    decision = str(toss.get("decision") or toss.get("toss_decision") or "").casefold()
    if decision in {"batting", "bat"}:
        decision = "bat"
    elif decision in {"field", "bowling", "bowl"}:
        decision = "field"
    else:
        decision = ""
    return _team_name(winner), decision



def _historical_records_for_match(artifact, fmt, gender, competition, venue, teams):
    profiles = artifact.get("inference_profiles", {}).get("historical_records", {})
    if not profiles:
        return {"status": "no_historical_record_file"}
    venue_key = _key(fmt, gender, venue)
    team_rows, matchup_rows, h2h_rows = [], [], []
    for team in teams:
        opponent = next((name for name in teams if name != team), "")
        team_rows.extend({"team": team, **row} for row in
            profiles.get("venue_team_score_bands", {}).get(_key(fmt, gender, venue, team), []))
        matchup_rows.extend({"batting_team": team, "bowling_team": opponent, **row} for row in
            profiles.get("venue_matchup_score_bands", {}).get(_key(fmt, gender, venue, team, opponent), []))
        h2h = profiles.get("head_to_head", {}).get(_key(fmt, gender, team, opponent))
        if h2h:
            h2h_rows.append({"team": team, "opponent": opponent, **h2h})
    competition_venue_key = _key(fmt, gender, competition, venue)
    competition_team_rows, competition_matchup_rows, competition_h2h_rows = [], [], []
    for team in teams:
        opponent = next((name for name in teams if name != team), "")
        competition_team_rows.extend({"team": team, **row} for row in
            profiles.get("competition_venue_team_score_bands", {}).get(_key(fmt, gender, competition, venue, team), []))
        competition_matchup_rows.extend({"batting_team": team, "bowling_team": opponent, **row} for row in
            profiles.get("competition_venue_matchup_score_bands", {}).get(_key(fmt, gender, competition, venue, team, opponent), []))
        comp_h2h = profiles.get("competition_head_to_head", {}).get(_key(fmt, gender, competition, team, opponent))
        if comp_h2h:
            competition_h2h_rows.append({"team": team, "opponent": opponent, **comp_h2h})
    checkpoint_rows = []
    prefix = competition_venue_key + "|"
    for key, row in profiles.get("checkpoint_states", {}).items():
        if not key.startswith(prefix):
            continue
        parts = key.split("|")
        if len(parts) >= 10 and parts[4] in teams and parts[5] in teams:
            checkpoint_rows.append({"batting_team": parts[4], "bowling_team": parts[5], **row})
    checkpoint_rows.sort(key=lambda row: (-row["matches"], row["innings"], row["checkpoint"], row["batting_team"], row["wickets"], row["runs_from"]))
    player_rows = []
    for source_row in profiles.get("player_patterns", []):
        if (source_row.get("format") != fmt or source_row.get("gender") != gender
                or source_row.get("team") not in teams or source_row.get("opponent") not in teams):
            continue
        row = dict(source_row)
        if row.get("competition") == competition and row.get("venue") == venue:
            row["history_scope"] = "same ground + competition"
            row["_scope_rank"] = 0
        elif row.get("competition") == competition:
            row["history_scope"] = "same competition, other grounds"
            row["_scope_rank"] = 1
        else:
            row["history_scope"] = "same format/gender, other competitions or grounds"
            row["_scope_rank"] = 2
        player_rows.append(row)
    player_rows.sort(key=lambda row: (
        row["_scope_rank"], -int(row.get("centuries", 0)),
        -int(row.get("five_wicket_hauls", 0)), -int(row.get("three_wicket_hauls", 0)),
        -int(row.get("milestone_50", 0)), str(row.get("player", "")),
    ))
    for row in player_rows:
        row.pop("_scope_rank", None)
    return {
        "status": "available", "venue": venue, "format": fmt, "gender": gender,
        "venue_score_bands": profiles.get("venue_score_bands", {}).get(venue_key, []),
        "venue_team_score_bands": team_rows,
        "venue_matchup_score_bands": matchup_rows,
        "competition_venue_score_bands": profiles.get("competition_venue_score_bands", {}).get(competition_venue_key, []),
        "competition_venue_team_score_bands": competition_team_rows,
        "competition_venue_matchup_score_bands": competition_matchup_rows,
        "head_to_head": h2h_rows,
        "competition_head_to_head": competition_h2h_rows,
        "checkpoint_states": checkpoint_rows[:160],
        "player_patterns": player_rows[:40],
        "minimum_matches": int(profiles.get("minimum_matches", 2)),
        "warning": profiles.get("warning", "Historical descriptive records only."),
    }


def build_match_scenario_payload(match, artifact):
    unsupported = _unsupported_match_reason(match)
    if unsupported:
        return {"status": "unsupported_match_conditions", "message": unsupported}
    fmt, competition, gender = _fixture_scope(match)
    if not fmt or not competition:
        return {"status": "unsupported_competition", "message": "Is competition ke liye verified scenario-model coverage nahi hai."}
    teams = [
        _team_name((match.get("teama") or {}).get("name")),
        _team_name((match.get("teamb") or {}).get("name")),
    ]
    if not all(teams) or teams[0].casefold() == teams[1].casefold():
        return {"status": "unavailable", "message": "Team identity resolve nahi hui."}
    venue_obj = match.get("venue") or {}
    venue = str(venue_obj.get("name") or venue_obj.get("venue") or "")
    historical_records = _historical_records_for_match(artifact, fmt, gender, competition, venue, teams)
    toss_winner, toss_decision = _actual_toss(match)
    if not toss_winner or not toss_decision:
        return {"status": "waiting_for_toss", "message": "Toss confirm hone ke baad scenario precompute hoga.", "historical_records": historical_records}
    batting_first = toss_winner if toss_decision == "bat" else (teams[1] if toss_winner.casefold() == teams[0].casefold() else teams[0])
    bowling_first = teams[1] if batting_first.casefold() == teams[0].casefold() else teams[0]
    total_overs = 20 if fmt in {"T20", "T20I", "T20_LEAGUE", "THE_HUNDRED"} else 50
    checkpoints = HUNDRED_CHECKPOINTS if fmt == "THE_HUNDRED" else (T20_CHECKPOINTS if fmt in {"T20", "T20I", "T20_LEAGUE"} else ODI_CHECKPOINTS)
    year = match.get("season") or (datetime.fromtimestamp(int(match.get("timestamp_start") or 0), timezone.utc).year if match.get("timestamp_start") else datetime.now(timezone.utc).year)
    bands = artifact["inference_profiles"].get("scenario_bands", {})
    first_scenarios = []
    for checkpoint in checkpoints:
        for wickets in range(0, 10):
            band_key = "competition:" + _key(fmt, gender, competition, 1, checkpoint, wickets)
            band = bands.get(band_key) or bands.get("format:" + _key(fmt, gender, 1, checkpoint, wickets))
            if not band:
                continue
            for quantile in ("q20", "q50", "q80"):
                score = int(round(float(band.get("score_" + quantile, 0))))
                if score < 0:
                    continue
                prediction = predict_checkpoint_state(
                    artifact, fmt=fmt, gender=gender, competition=competition,
                    venue=venue, batting_team=batting_first, bowling_team=bowling_first,
                    season=year, toss_decision=toss_decision, toss_winner=toss_winner,
                    innings=1, checkpoint=checkpoint, runs=score, wickets=wickets,
                )
                if prediction:
                    first_scenarios.append({"quantile": quantile, **prediction})
    # The browser checkpoint model never consumes provider live scores, scorecards,
    # innings totals, or provider targets. All in-play state is entered manually.
    chase_scenarios = []
    target = None
    live_state = None
    return {
        "status": "ready" if first_scenarios else "no_checkpoint_data",
        "model": "checkpoint-scenario-v1",
        "format": fmt, "competition": competition,
        "historical_records": historical_records,
        "toss": {"winner": toss_winner, "decision": toss_decision},
        "first_innings_scenarios": first_scenarios,
        "chase_scenarios": chase_scenarios,
        "target": target or None,
        "note": "Naya model purane Colab model se alag hai. In-play score aur target sirf manual user input se liye jate hain; provider live scorecards ignore hote hain.",
    }
