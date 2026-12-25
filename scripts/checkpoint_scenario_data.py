"""Build checkpoint-state training rows and an honest team coverage matrix.

Research-only. Reads the locked Cricsheet archives; never touches production data.
Each sample is a completed-over snapshot at the exact approved checkpoints.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

try:
    from scripts.download_cricsheet_training_data import collect_matches, fetch_archive, load_scope
    from scripts.cricsheet_features import extract_match_summary, build_chronological_training_rows
    from scripts.cricket_identity import resolve_ground_name
except ModuleNotFoundError as exc:
    if exc.name != "scripts":
        raise
    from download_cricsheet_training_data import collect_matches, fetch_archive, load_scope
    from cricsheet_features import extract_match_summary, build_chronological_training_rows
    from cricket_identity import resolve_ground_name

ROOT = Path(__file__).resolve().parents[1]
CHECKPOINTS = {"ODI": (10, 20, 30, 40, 50), "T20I": (6, 10, 15, 20), "T20_LEAGUE": (6, 10, 15, 20), "THE_HUNDRED": (5, 10, 15, 20)}
MAX_WICKETS = 10


def normalize_checkpoint_venue(value):
    """Use the same verified ground identity registry for training and live inference."""
    canonical, _status = resolve_ground_name(value)
    return canonical or "UNKNOWN"


def _delivery_totals(innings, balls_per_over):
    score = wickets = legal_balls = 0
    snapshots = {}
    for over in innings.get("overs") or []:
        for delivery in over.get("deliveries") or []:
            runs = delivery.get("runs") or {}
            extras = delivery.get("extras") or {}
            score += int(runs.get("total") or 0)
            wickets += len(delivery.get("wickets") or [])
            wides = int(extras.get("wides") or 0) > 0
            no_balls = int(extras.get("noballs", extras.get("no_balls", 0)) or 0) > 0
            if not wides and not no_balls:
                legal_balls += 1
        completed = legal_balls // max(1, balls_per_over)
        if completed in CHECKPOINTS.get(str(innings.get("_format") or "T20I"), ()):
            snapshots[completed] = {
                "overs": completed, "runs": score, "wickets": min(MAX_WICKETS, wickets),
                "legal_balls": legal_balls,
            }
    return snapshots, score, min(MAX_WICKETS, wickets), legal_balls


def _is_probability_checkpoint(is_chase, checkpoint, regulation_overs):
    """Terminal chase checkpoints are resolved results, not future probabilities."""
    return not (is_chase and int(checkpoint) == int(regulation_overs))


def _is_standard_target(innings_raw, first_total, regulation_overs):
    """Accept an ordinary full-length chase target; reject revised/DLS targets."""
    if not innings_raw:
        return False
    if innings_raw[0].get("target"):
        return False
    if len(innings_raw) < 2:
        return True
    target = innings_raw[1].get("target")
    if not target:
        return True
    try:
        return (
            int(target.get("runs")) == int(first_total) + 1
            and int(target.get("overs")) == int(regulation_overs)
        )
    except (TypeError, ValueError):
        return False


def _raw_innings_snapshots(raw_innings, fmt, balls_per_over):
    score = wickets = legal_balls = 0
    snapshots = {}
    checkpoints = CHECKPOINTS[fmt]
    for over in raw_innings.get("overs") or []:
        for delivery in over.get("deliveries") or []:
            runs = delivery.get("runs") or {}
            extras = delivery.get("extras") or {}
            score += int(runs.get("total") or 0)
            wickets += len(delivery.get("wickets") or [])
            wides = int(extras.get("wides") or 0) > 0
            no_balls = int(extras.get("noballs", extras.get("no_balls", 0)) or 0) > 0
            if not wides and not no_balls:
                legal_balls += 1
        completed = legal_balls // max(1, balls_per_over)
        if completed in checkpoints and legal_balls % max(1, balls_per_over) == 0:
            snapshots[completed] = {
                "overs": completed, "runs": score, "wickets": min(MAX_WICKETS, wickets),
                "legal_balls": legal_balls,
            }
    return snapshots, score, min(MAX_WICKETS, wickets), legal_balls


def build_checkpoint_dataset(matches, source_archive_name=None, source_competition=None):
    """Return per-checkpoint states plus team/competition coverage."""
    scope = load_scope()
    allowed = set(scope["existing_t20_leagues"])
    # The downloader and checkpoint builder share the same single master ZIP.
    # Competition/gender/format filtering is performed by extract_match_summary.
    if source_archive_name:
        sources = [("Cricsheet dedicated archive", source_archive_name, source_competition)]
    else:
        sources = [("Cricsheet complete JSON history", scope.get("master_archive", "all_json.zip"), None)]
    match_index = {(m["match_id"], m["date"], tuple(m["teams"]), m["format"], m["competition"]): m for m in matches}
    # Reuse the existing chronological, same-day-safe team/venue history builder.
    pre_match = {
        (row["match_id"], row["match_date"], tuple(sorted((row["team1"], row["team2"])))): row
        for row in build_chronological_training_rows(matches)
        if row.get("match_id") and row.get("match_date") and row.get("team1") and row.get("team2")
    }
    states, coverage = [], defaultdict(lambda: {
        "matches": set(), "innings": 0, "deliveries": 0, "seasons": set(),
        "venues": set(), "opponents": set(), "checkpoint_states": 0,
        "first_date": None, "last_date": None,
    })
    archive_report = {}
    player_patterns = defaultdict(lambda: {
        "appearances": 0, "events": 0, "milestone_50": 0, "centuries": 0,
        "three_wicket_hauls": 0, "five_wicket_hauls": 0,
        "team_wins": 0, "team_losses": 0, "runs_total": 0, "wickets_total": 0,
        "first_date": None, "last_date": None,
    })
    for label, archive_name, competition in sources:
        archive = fetch_archive(archive_name)
        accepted_files = 0
        for filename in sorted(n for n in archive.namelist() if n.lower().endswith(".json")):
            payload = json.loads(archive.read(filename).decode("utf-8"))
            normalized = extract_match_summary(
                payload, match_id=Path(filename).stem, source_competition=competition,
                allowed_leagues=allowed,
            )
            if normalized is None:
                continue
            key = (normalized["match_id"], normalized["date"], tuple(normalized["teams"]),
                   normalized["format"], normalized["competition"])
            if key not in match_index:
                continue
            accepted_files += 1
            info = payload.get("info") or {}
            fmt = normalized["format"]
            teams = normalized["teams"]
            venue = normalize_checkpoint_venue(normalized.get("venue") or "UNKNOWN")
            season = str(info.get("season") or normalized["date"][:4])
            toss = info.get("toss") or {}
            toss_winner = str(normalized.get("toss_winner") or "")
            toss_decision = str(toss.get("decision") or "unknown")
            all_innings = payload.get("innings") or []
            # Ties/super overs, DLS/revised targets and shortened first innings are
            # held out until a dedicated target/overs-aware treatment is validated.
            if any(x.get("super_over") for x in all_innings):
                continue
            innings_raw = list(all_innings)
            outcome = info.get("outcome") or {}
            method = str(outcome.get("method") or "").casefold()
            if "dls" in method or "duckworth" in method:
                continue
            first_innings = innings_raw[0] if innings_raw else {}
            first_batting = str(first_innings.get("team") or "")
            first_summary = normalized["innings"][0] if normalized["innings"] else {}
            first_total = int(first_summary.get("runs") or 0)
            balls_per_over = int(info.get("balls_per_over") or 6)
            regulation_overs = 50 if fmt == "ODI" else 20
            if not _is_standard_target(innings_raw, first_total, regulation_overs):
                continue
            # Build independent descriptive player milestones from delivery-derived
            # Cricsheet summaries. These records never enter model features.
            for player_innings in normalized["innings"][:2]:
                bat_team = str(player_innings.get("batting_team") or "")
                bowl_team = str(player_innings.get("bowling_team") or "")
                for player_name, stats in (player_innings.get("batters") or {}).items():
                    runs = int(stats.get("runs") or 0)
                    if runs < 50 or not bat_team or not bowl_team:
                        continue
                    key = (fmt, normalized["gender"], normalized["competition"], venue,
                           "batter", bat_team, bowl_team, str(player_name))
                    row = player_patterns[key]
                    row["appearances"] += 1
                    row["events"] += 1
                    row["milestone_50"] += int(runs >= 50)
                    row["centuries"] += int(runs >= 100)
                    row["team_wins"] += int(normalized["winner"] == bat_team)
                    row["team_losses"] += int(normalized["winner"] != bat_team)
                    row["runs_total"] += runs
                    row["first_date"] = min(row["first_date"], normalized["date"]) if row["first_date"] else normalized["date"]
                    row["last_date"] = max(row["last_date"], normalized["date"]) if row["last_date"] else normalized["date"]
                for player_name, stats in (player_innings.get("bowlers") or {}).items():
                    wickets = int(stats.get("wickets") or 0)
                    if wickets < 3 or not bowl_team or not bat_team:
                        continue
                    key = (fmt, normalized["gender"], normalized["competition"], venue,
                           "bowler", bowl_team, bat_team, str(player_name))
                    row = player_patterns[key]
                    row["appearances"] += 1
                    row["events"] += 1
                    row["three_wicket_hauls"] += int(wickets >= 3)
                    row["five_wicket_hauls"] += int(wickets >= 5)
                    row["team_wins"] += int(normalized["winner"] == bowl_team)
                    row["team_losses"] += int(normalized["winner"] != bowl_team)
                    row["wickets_total"] += wickets
                    row["first_date"] = min(row["first_date"], normalized["date"]) if row["first_date"] else normalized["date"]
                    row["last_date"] = max(row["last_date"], normalized["date"]) if row["last_date"] else normalized["date"]
            # A first innings ending early with wickets in hand is likely shortened;
            # do not silently train it as a standard-innings example.
            if int(first_summary.get("legal_balls") or 0) < regulation_overs * balls_per_over and int(first_summary.get("wickets") or 0) < 10:
                continue
            for index, raw_innings in enumerate(innings_raw[:2]):
                batting = str(raw_innings.get("team") or "")
                bowling = next((t for t in teams if t != batting), "")
                if batting not in teams or not bowling:
                    continue
                snapshots, final_runs, final_wickets, final_balls = _raw_innings_snapshots(
                    raw_innings, fmt, balls_per_over
                )
                innings_no = index + 1
                is_chase = innings_no == 2
                target = first_total + 1 if is_chase else 0
                match_winner = normalized["winner"]
                batting_won = int(match_winner == batting)
                cov = coverage[(fmt, normalized["gender"], normalized["competition"], batting)]
                cov["matches"].add(normalized["match_id"])
                cov["innings"] += 1
                cov["deliveries"] += sum(len(o.get("deliveries") or []) for o in raw_innings.get("overs") or [])
                cov["seasons"].add(season)
                cov["venues"].add(venue)
                cov["opponents"].add(bowling)
                cov["first_date"] = min(cov["first_date"], normalized["date"]) if cov["first_date"] else normalized["date"]
                cov["last_date"] = max(cov["last_date"], normalized["date"]) if cov["last_date"] else normalized["date"]
                context_key = (normalized["match_id"], normalized["date"], tuple(sorted(teams)))
                context = pre_match.get(context_key, {})
                batting_side = "team1" if batting == context.get("team1") else "team2"
                bowling_side = "team2" if batting_side == "team1" else "team1"
                context_features = {
                    "batting_elo": context.get(f"{batting_side}_elo"),
                    "bowling_elo": context.get(f"{bowling_side}_elo"),
                    "batting_recent_win_rate_5": context.get(f"{batting_side}_win_rate_5"),
                    "batting_recent_win_rate_10": context.get(f"{batting_side}_win_rate_10"),
                    "batting_recent_runs_10": context.get(f"{batting_side}_runs_10"),
                    "batting_recent_wickets_lost_10": context.get(f"{batting_side}_wickets_lost_10"),
                    "batting_recent_run_rate_10": context.get(f"{batting_side}_run_rate_10"),
                    "batting_recent_powerplay_run_rate_10": context.get(f"{batting_side}_powerplay_run_rate_10"),
                    "batting_recent_middle_run_rate_10": context.get(f"{batting_side}_middle_run_rate_10"),
                    "batting_recent_death_run_rate_10": context.get(f"{batting_side}_death_run_rate_10"),
                    "bowling_recent_economy_10": context.get(f"{bowling_side}_bowling_economy_10"),
                    "bowling_recent_wickets_10": context.get(f"{bowling_side}_bowling_wickets_10"),
                    "bowling_recent_dot_rate_10": context.get(f"{bowling_side}_bowling_dot_rate_10"),
                    "bowling_recent_death_wickets_10": context.get(f"{bowling_side}_death_wickets_10"),
                    "bowling_recent_death_run_rate_10": context.get(f"{bowling_side}_death_run_rate_10"),
                    "batting_comp_recent_runs_10": context.get(f"{batting_side}_comp_runs_10"),
                    "batting_comp_recent_run_rate_10": context.get(f"{batting_side}_comp_run_rate_10"),
                    "bowling_comp_recent_economy_10": context.get(f"{bowling_side}_comp_bowling_economy_10"),
                    "bowling_comp_recent_wickets_10": context.get(f"{bowling_side}_comp_bowling_wickets_10"),
                    "venue_first_innings_runs_avg_10": context.get("venue_first_innings_runs_avg_10"),
                    "venue_bat_first_win_rate_10": context.get("venue_bat_first_win_rate_10"),
                    "matchup_win_rate_10": (
                        context.get("h2h_team1_win_rate_10")
                        if batting_side == "team1"
                        else (1.0 - context["h2h_team1_win_rate_10"]
                              if context.get("h2h_team1_win_rate_10") is not None else None)
                    ),
                    "batting_matches_3m": context.get(f"{batting_side}_matches_3m"),
                    "bowling_matches_3m": context.get(f"{bowling_side}_matches_3m"),
                    "batting_comp_matches_3m": context.get(f"{batting_side}_comp_matches_3m"),
                    "bowling_comp_matches_3m": context.get(f"{bowling_side}_comp_matches_3m"),
                    "batting_win_rate_3m": context.get(f"{batting_side}_win_3m"),
                    "batting_run_rate_3m": context.get(f"{batting_side}_run_rate_3m"),
                    "batting_bowling_economy_3m": context.get(f"{batting_side}_bowling_economy_3m"),
                    "batting_bowling_wickets_3m": context.get(f"{batting_side}_bowling_wickets_3m"),
                    "batting_death_run_rate_3m": context.get(f"{batting_side}_death_run_rate_3m"),
                    "batting_wickets_lost_3m": context.get(f"{batting_side}_wickets_lost_3m"),
                    "batting_comp_win_rate_3m": context.get(f"{batting_side}_comp_win_3m"),
                    "batting_comp_run_rate_3m": context.get(f"{batting_side}_comp_run_rate_3m"),
                    "bowling_win_rate_3m": context.get(f"{bowling_side}_win_3m"),
                    "bowling_run_rate_3m": context.get(f"{bowling_side}_run_rate_3m"),
                    "bowling_bowling_economy_3m": context.get(f"{bowling_side}_bowling_economy_3m"),
                    "bowling_bowling_wickets_3m": context.get(f"{bowling_side}_bowling_wickets_3m"),
                    "bowling_death_run_rate_3m": context.get(f"{bowling_side}_death_run_rate_3m"),
                    "bowling_wickets_lost_3m": context.get(f"{bowling_side}_wickets_lost_3m"),
                    "bowling_comp_win_rate_3m": context.get(f"{bowling_side}_comp_win_3m"),
                    "bowling_comp_run_rate_3m": context.get(f"{bowling_side}_comp_run_rate_3m"),
                    "competition_scoring_runs_3m": context.get("competition_scoring_runs_3m"),
                    "competition_scoring_rate_3m": context.get("competition_scoring_rate_3m"),
                    "format_scoring_runs_3m": context.get("format_scoring_runs_3m"),
                    "format_scoring_rate_3m": context.get("format_scoring_rate_3m"),
                    "batting_matches_6m": context.get(f"{batting_side}_matches_6m"),
                    "bowling_matches_6m": context.get(f"{bowling_side}_matches_6m"),
                    "batting_comp_matches_6m": context.get(f"{batting_side}_comp_matches_6m"),
                    "bowling_comp_matches_6m": context.get(f"{bowling_side}_comp_matches_6m"),
                    "batting_win_rate_6m": context.get(f"{batting_side}_win_6m"),
                    "batting_run_rate_6m": context.get(f"{batting_side}_run_rate_6m"),
                    "batting_bowling_economy_6m": context.get(f"{batting_side}_bowling_economy_6m"),
                    "batting_bowling_wickets_6m": context.get(f"{batting_side}_bowling_wickets_6m"),
                    "batting_death_run_rate_6m": context.get(f"{batting_side}_death_run_rate_6m"),
                    "batting_wickets_lost_6m": context.get(f"{batting_side}_wickets_lost_6m"),
                    "batting_comp_win_rate_6m": context.get(f"{batting_side}_comp_win_6m"),
                    "batting_comp_run_rate_6m": context.get(f"{batting_side}_comp_run_rate_6m"),
                    "bowling_win_rate_6m": context.get(f"{bowling_side}_win_6m"),
                    "bowling_run_rate_6m": context.get(f"{bowling_side}_run_rate_6m"),
                    "bowling_bowling_economy_6m": context.get(f"{bowling_side}_bowling_economy_6m"),
                    "bowling_bowling_wickets_6m": context.get(f"{bowling_side}_bowling_wickets_6m"),
                    "bowling_death_run_rate_6m": context.get(f"{bowling_side}_death_run_rate_6m"),
                    "bowling_wickets_lost_6m": context.get(f"{bowling_side}_wickets_lost_6m"),
                    "bowling_comp_win_rate_6m": context.get(f"{bowling_side}_comp_win_6m"),
                    "bowling_comp_run_rate_6m": context.get(f"{bowling_side}_comp_run_rate_6m"),
                    "competition_scoring_runs_6m": context.get("competition_scoring_runs_6m"),
                    "competition_scoring_rate_6m": context.get("competition_scoring_rate_6m"),
                    "format_scoring_runs_6m": context.get("format_scoring_runs_6m"),
                    "format_scoring_rate_6m": context.get("format_scoring_rate_6m"),
                    "batting_matches_9m": context.get(f"{batting_side}_matches_9m"),
                    "bowling_matches_9m": context.get(f"{bowling_side}_matches_9m"),
                    "batting_comp_matches_9m": context.get(f"{batting_side}_comp_matches_9m"),
                    "bowling_comp_matches_9m": context.get(f"{bowling_side}_comp_matches_9m"),
                    "batting_win_rate_9m": context.get(f"{batting_side}_win_9m"),
                    "batting_run_rate_9m": context.get(f"{batting_side}_run_rate_9m"),
                    "batting_bowling_economy_9m": context.get(f"{batting_side}_bowling_economy_9m"),
                    "batting_bowling_wickets_9m": context.get(f"{batting_side}_bowling_wickets_9m"),
                    "batting_death_run_rate_9m": context.get(f"{batting_side}_death_run_rate_9m"),
                    "batting_wickets_lost_9m": context.get(f"{batting_side}_wickets_lost_9m"),
                    "batting_comp_win_rate_9m": context.get(f"{batting_side}_comp_win_9m"),
                    "batting_comp_run_rate_9m": context.get(f"{batting_side}_comp_run_rate_9m"),
                    "bowling_win_rate_9m": context.get(f"{bowling_side}_win_9m"),
                    "bowling_run_rate_9m": context.get(f"{bowling_side}_run_rate_9m"),
                    "bowling_bowling_economy_9m": context.get(f"{bowling_side}_bowling_economy_9m"),
                    "bowling_bowling_wickets_9m": context.get(f"{bowling_side}_bowling_wickets_9m"),
                    "bowling_death_run_rate_9m": context.get(f"{bowling_side}_death_run_rate_9m"),
                    "bowling_wickets_lost_9m": context.get(f"{bowling_side}_wickets_lost_9m"),
                    "bowling_comp_win_rate_9m": context.get(f"{bowling_side}_comp_win_9m"),
                    "bowling_comp_run_rate_9m": context.get(f"{bowling_side}_comp_run_rate_9m"),
                    "competition_scoring_runs_9m": context.get("competition_scoring_runs_9m"),
                    "competition_scoring_rate_9m": context.get("competition_scoring_rate_9m"),
                    "format_scoring_runs_9m": context.get("format_scoring_runs_9m"),
                    "format_scoring_rate_9m": context.get("format_scoring_rate_9m"),
                    "batting_matches_12m": context.get(f"{batting_side}_matches_12m"),
                    "bowling_matches_12m": context.get(f"{bowling_side}_matches_12m"),
                    "batting_comp_matches_12m": context.get(f"{batting_side}_comp_matches_12m"),
                    "bowling_comp_matches_12m": context.get(f"{bowling_side}_comp_matches_12m"),
                    "batting_win_rate_12m": context.get(f"{batting_side}_win_12m"),
                    "batting_run_rate_12m": context.get(f"{batting_side}_run_rate_12m"),
                    "batting_bowling_economy_12m": context.get(f"{batting_side}_bowling_economy_12m"),
                    "batting_bowling_wickets_12m": context.get(f"{batting_side}_bowling_wickets_12m"),
                    "batting_death_run_rate_12m": context.get(f"{batting_side}_death_run_rate_12m"),
                    "batting_wickets_lost_12m": context.get(f"{batting_side}_wickets_lost_12m"),
                    "batting_comp_win_rate_12m": context.get(f"{batting_side}_comp_win_12m"),
                    "batting_comp_run_rate_12m": context.get(f"{batting_side}_comp_run_rate_12m"),
                    "bowling_win_rate_12m": context.get(f"{bowling_side}_win_12m"),
                    "bowling_run_rate_12m": context.get(f"{bowling_side}_run_rate_12m"),
                    "bowling_bowling_economy_12m": context.get(f"{bowling_side}_bowling_economy_12m"),
                    "bowling_bowling_wickets_12m": context.get(f"{bowling_side}_bowling_wickets_12m"),
                    "bowling_death_run_rate_12m": context.get(f"{bowling_side}_death_run_rate_12m"),
                    "bowling_wickets_lost_12m": context.get(f"{bowling_side}_wickets_lost_12m"),
                    "bowling_comp_win_rate_12m": context.get(f"{bowling_side}_comp_win_12m"),
                    "bowling_comp_run_rate_12m": context.get(f"{bowling_side}_comp_run_rate_12m"),
                    "competition_scoring_runs_12m": context.get("competition_scoring_runs_12m"),
                    "competition_scoring_rate_12m": context.get("competition_scoring_rate_12m"),
                    "format_scoring_runs_12m": context.get("format_scoring_runs_12m"),
                    "format_scoring_rate_12m": context.get("format_scoring_rate_12m"),
                    "batting_matches_2y": context.get(f"{batting_side}_matches_2y"),
                    "bowling_matches_2y": context.get(f"{bowling_side}_matches_2y"),
                    "batting_comp_matches_2y": context.get(f"{batting_side}_comp_matches_2y"),
                    "bowling_comp_matches_2y": context.get(f"{bowling_side}_comp_matches_2y"),
                    "batting_win_rate_2y": context.get(f"{batting_side}_win_2y"),
                    "batting_run_rate_2y": context.get(f"{batting_side}_run_rate_2y"),
                    "batting_bowling_economy_2y": context.get(f"{batting_side}_bowling_economy_2y"),
                    "batting_bowling_wickets_2y": context.get(f"{batting_side}_bowling_wickets_2y"),
                    "batting_death_run_rate_2y": context.get(f"{batting_side}_death_run_rate_2y"),
                    "batting_wickets_lost_2y": context.get(f"{batting_side}_wickets_lost_2y"),
                    "batting_comp_win_rate_2y": context.get(f"{batting_side}_comp_win_2y"),
                    "batting_comp_run_rate_2y": context.get(f"{batting_side}_comp_run_rate_2y"),
                    "bowling_win_rate_2y": context.get(f"{bowling_side}_win_2y"),
                    "bowling_run_rate_2y": context.get(f"{bowling_side}_run_rate_2y"),
                    "bowling_bowling_economy_2y": context.get(f"{bowling_side}_bowling_economy_2y"),
                    "bowling_bowling_wickets_2y": context.get(f"{bowling_side}_bowling_wickets_2y"),
                    "bowling_death_run_rate_2y": context.get(f"{bowling_side}_death_run_rate_2y"),
                    "bowling_wickets_lost_2y": context.get(f"{bowling_side}_wickets_lost_2y"),
                    "bowling_comp_win_rate_2y": context.get(f"{bowling_side}_comp_win_2y"),
                    "bowling_comp_run_rate_2y": context.get(f"{bowling_side}_comp_run_rate_2y"),
                    "competition_scoring_runs_2y": context.get("competition_scoring_runs_2y"),
                    "competition_scoring_rate_2y": context.get("competition_scoring_rate_2y"),
                    "format_scoring_runs_2y": context.get("format_scoring_runs_2y"),
                    "format_scoring_rate_2y": context.get("format_scoring_rate_2y"),
                    "batting_matches_3y": context.get(f"{batting_side}_matches_3y"),
                    "bowling_matches_3y": context.get(f"{bowling_side}_matches_3y"),
                    "batting_comp_matches_3y": context.get(f"{batting_side}_comp_matches_3y"),
                    "bowling_comp_matches_3y": context.get(f"{bowling_side}_comp_matches_3y"),
                    "batting_win_rate_3y": context.get(f"{batting_side}_win_3y"),
                    "batting_run_rate_3y": context.get(f"{batting_side}_run_rate_3y"),
                    "batting_bowling_economy_3y": context.get(f"{batting_side}_bowling_economy_3y"),
                    "batting_bowling_wickets_3y": context.get(f"{batting_side}_bowling_wickets_3y"),
                    "batting_death_run_rate_3y": context.get(f"{batting_side}_death_run_rate_3y"),
                    "batting_wickets_lost_3y": context.get(f"{batting_side}_wickets_lost_3y"),
                    "batting_comp_win_rate_3y": context.get(f"{batting_side}_comp_win_3y"),
                    "batting_comp_run_rate_3y": context.get(f"{batting_side}_comp_run_rate_3y"),
                    "bowling_win_rate_3y": context.get(f"{bowling_side}_win_3y"),
                    "bowling_run_rate_3y": context.get(f"{bowling_side}_run_rate_3y"),
                    "bowling_bowling_economy_3y": context.get(f"{bowling_side}_bowling_economy_3y"),
                    "bowling_bowling_wickets_3y": context.get(f"{bowling_side}_bowling_wickets_3y"),
                    "bowling_death_run_rate_3y": context.get(f"{bowling_side}_death_run_rate_3y"),
                    "bowling_wickets_lost_3y": context.get(f"{bowling_side}_wickets_lost_3y"),
                    "bowling_comp_win_rate_3y": context.get(f"{bowling_side}_comp_win_3y"),
                    "bowling_comp_run_rate_3y": context.get(f"{bowling_side}_comp_run_rate_3y"),
                    "competition_scoring_runs_3y": context.get("competition_scoring_runs_3y"),
                    "competition_scoring_rate_3y": context.get("competition_scoring_rate_3y"),
                    "format_scoring_runs_3y": context.get("format_scoring_runs_3y"),
                    "format_scoring_rate_3y": context.get("format_scoring_rate_3y"),
                    "batting_matches_5y": context.get(f"{batting_side}_matches_5y"),
                    "bowling_matches_5y": context.get(f"{bowling_side}_matches_5y"),
                    "batting_comp_matches_5y": context.get(f"{batting_side}_comp_matches_5y"),
                    "bowling_comp_matches_5y": context.get(f"{bowling_side}_comp_matches_5y"),
                    "batting_win_rate_5y": context.get(f"{batting_side}_win_5y"),
                    "batting_run_rate_5y": context.get(f"{batting_side}_run_rate_5y"),
                    "batting_bowling_economy_5y": context.get(f"{batting_side}_bowling_economy_5y"),
                    "batting_bowling_wickets_5y": context.get(f"{batting_side}_bowling_wickets_5y"),
                    "batting_death_run_rate_5y": context.get(f"{batting_side}_death_run_rate_5y"),
                    "batting_wickets_lost_5y": context.get(f"{batting_side}_wickets_lost_5y"),
                    "batting_comp_win_rate_5y": context.get(f"{batting_side}_comp_win_5y"),
                    "batting_comp_run_rate_5y": context.get(f"{batting_side}_comp_run_rate_5y"),
                    "bowling_win_rate_5y": context.get(f"{bowling_side}_win_5y"),
                    "bowling_run_rate_5y": context.get(f"{bowling_side}_run_rate_5y"),
                    "bowling_bowling_economy_5y": context.get(f"{bowling_side}_bowling_economy_5y"),
                    "bowling_bowling_wickets_5y": context.get(f"{bowling_side}_bowling_wickets_5y"),
                    "bowling_death_run_rate_5y": context.get(f"{bowling_side}_death_run_rate_5y"),
                    "bowling_wickets_lost_5y": context.get(f"{bowling_side}_wickets_lost_5y"),
                    "bowling_comp_win_rate_5y": context.get(f"{bowling_side}_comp_win_5y"),
                    "bowling_comp_run_rate_5y": context.get(f"{bowling_side}_comp_run_rate_5y"),
                    "competition_scoring_runs_5y": context.get("competition_scoring_runs_5y"),
                    "competition_scoring_rate_5y": context.get("competition_scoring_rate_5y"),
                    "format_scoring_runs_5y": context.get("format_scoring_runs_5y"),
                    "format_scoring_rate_5y": context.get("format_scoring_rate_5y"),
                    "batting_matches_12m": context.get(f"{batting_side}_matches_12m"),
                    "bowling_matches_12m": context.get(f"{bowling_side}_matches_12m"),
                    "batting_comp_matches_12m": context.get(f"{batting_side}_comp_matches_12m"),
                    "bowling_comp_matches_12m": context.get(f"{bowling_side}_comp_matches_12m"),
                    "batting_matches_3y": context.get(f"{batting_side}_matches_3y"),
                    "bowling_matches_3y": context.get(f"{bowling_side}_matches_3y"),
                    "batting_comp_matches_3y": context.get(f"{batting_side}_comp_matches_3y"),
                    "bowling_comp_matches_3y": context.get(f"{bowling_side}_comp_matches_3y"),
                    "batting_matches_5y": context.get(f"{batting_side}_matches_5y"),
                    "bowling_matches_5y": context.get(f"{bowling_side}_matches_5y"),
                    "batting_comp_matches_5y": context.get(f"{batting_side}_comp_matches_5y"),
                    "bowling_comp_matches_5y": context.get(f"{bowling_side}_comp_matches_5y"),
                    "batting_win_rate_12m": context.get(f"{batting_side}_win_12m"),
                    "bowling_win_rate_12m": context.get(f"{bowling_side}_win_12m"),
                    "batting_run_rate_12m": context.get(f"{batting_side}_run_rate_12m"),
                    "bowling_run_rate_12m": context.get(f"{bowling_side}_run_rate_12m"),
                    "batting_bowling_economy_12m": context.get(f"{batting_side}_bowling_economy_12m"),
                    "bowling_bowling_economy_12m": context.get(f"{bowling_side}_bowling_economy_12m"),
                    "batting_bowling_wickets_12m": context.get(f"{batting_side}_bowling_wickets_12m"),
                    "bowling_bowling_wickets_12m": context.get(f"{bowling_side}_bowling_wickets_12m"),
                    "batting_death_run_rate_12m": context.get(f"{batting_side}_death_run_rate_12m"),
                    "bowling_death_run_rate_12m": context.get(f"{bowling_side}_death_run_rate_12m"),
                    "batting_wickets_lost_12m": context.get(f"{batting_side}_wickets_lost_12m"),
                    "bowling_wickets_lost_12m": context.get(f"{bowling_side}_wickets_lost_12m"),
                    "batting_comp_win_rate_12m": context.get(f"{batting_side}_comp_win_12m"),
                    "bowling_comp_win_rate_12m": context.get(f"{bowling_side}_comp_win_12m"),
                    "batting_comp_run_rate_12m": context.get(f"{batting_side}_comp_run_rate_12m"),
                    "bowling_comp_run_rate_12m": context.get(f"{bowling_side}_comp_run_rate_12m"),
                    "competition_scoring_runs_12m": context.get("competition_scoring_runs_12m"),
                    "competition_scoring_rate_12m": context.get("competition_scoring_rate_12m"),
                    "format_scoring_runs_12m": context.get("format_scoring_runs_12m"),
                    "format_scoring_rate_12m": context.get("format_scoring_rate_12m"),
                    "batting_win_rate_3y": context.get(f"{batting_side}_win_3y"),
                    "bowling_win_rate_3y": context.get(f"{bowling_side}_win_3y"),
                    "batting_run_rate_3y": context.get(f"{batting_side}_run_rate_3y"),
                    "bowling_run_rate_3y": context.get(f"{bowling_side}_run_rate_3y"),
                    "batting_bowling_economy_3y": context.get(f"{batting_side}_bowling_economy_3y"),
                    "bowling_bowling_economy_3y": context.get(f"{bowling_side}_bowling_economy_3y"),
                    "batting_bowling_wickets_3y": context.get(f"{batting_side}_bowling_wickets_3y"),
                    "bowling_bowling_wickets_3y": context.get(f"{bowling_side}_bowling_wickets_3y"),
                    "batting_death_run_rate_3y": context.get(f"{batting_side}_death_run_rate_3y"),
                    "bowling_death_run_rate_3y": context.get(f"{bowling_side}_death_run_rate_3y"),
                    "batting_wickets_lost_3y": context.get(f"{batting_side}_wickets_lost_3y"),
                    "bowling_wickets_lost_3y": context.get(f"{bowling_side}_wickets_lost_3y"),
                    "batting_comp_win_rate_3y": context.get(f"{batting_side}_comp_win_3y"),
                    "bowling_comp_win_rate_3y": context.get(f"{bowling_side}_comp_win_3y"),
                    "batting_comp_run_rate_3y": context.get(f"{batting_side}_comp_run_rate_3y"),
                    "bowling_comp_run_rate_3y": context.get(f"{bowling_side}_comp_run_rate_3y"),
                    "competition_scoring_runs_3y": context.get("competition_scoring_runs_3y"),
                    "competition_scoring_rate_3y": context.get("competition_scoring_rate_3y"),
                    "format_scoring_runs_3y": context.get("format_scoring_runs_3y"),
                    "format_scoring_rate_3y": context.get("format_scoring_rate_3y"),
                    "batting_win_rate_5y": context.get(f"{batting_side}_win_5y"),
                    "bowling_win_rate_5y": context.get(f"{bowling_side}_win_5y"),
                    "batting_run_rate_5y": context.get(f"{batting_side}_run_rate_5y"),
                    "bowling_run_rate_5y": context.get(f"{bowling_side}_run_rate_5y"),
                    "batting_bowling_economy_5y": context.get(f"{batting_side}_bowling_economy_5y"),
                    "bowling_bowling_economy_5y": context.get(f"{bowling_side}_bowling_economy_5y"),
                    "batting_bowling_wickets_5y": context.get(f"{batting_side}_bowling_wickets_5y"),
                    "bowling_bowling_wickets_5y": context.get(f"{bowling_side}_bowling_wickets_5y"),
                    "batting_death_run_rate_5y": context.get(f"{batting_side}_death_run_rate_5y"),
                    "bowling_death_run_rate_5y": context.get(f"{bowling_side}_death_run_rate_5y"),
                    "batting_wickets_lost_5y": context.get(f"{batting_side}_wickets_lost_5y"),
                    "bowling_wickets_lost_5y": context.get(f"{bowling_side}_wickets_lost_5y"),
                    "batting_comp_win_rate_5y": context.get(f"{batting_side}_comp_win_5y"),
                    "bowling_comp_win_rate_5y": context.get(f"{bowling_side}_comp_win_5y"),
                    "batting_comp_run_rate_5y": context.get(f"{batting_side}_comp_run_rate_5y"),
                    "bowling_comp_run_rate_5y": context.get(f"{bowling_side}_comp_run_rate_5y"),
                    "competition_scoring_runs_5y": context.get("competition_scoring_runs_5y"),
                    "competition_scoring_rate_5y": context.get("competition_scoring_rate_5y"),
                    "format_scoring_runs_5y": context.get("format_scoring_runs_5y"),
                    "format_scoring_rate_5y": context.get("format_scoring_rate_5y"),
                }
                for checkpoint_index, checkpoint in enumerate(CHECKPOINTS[fmt]):
                    state = snapshots.get(checkpoint)
                    if not state:
                        continue
                    # Once the chase reaches its terminal checkpoint, the actual
                    # result is known; do not train a speculative win probability.
                    if not _is_probability_checkpoint(is_chase, checkpoint, regulation_overs):
                        continue
                    next_checkpoint = (
                        CHECKPOINTS[fmt][checkpoint_index + 1]
                        if checkpoint_index + 1 < len(CHECKPOINTS[fmt]) else None
                    )
                    next_state = snapshots.get(next_checkpoint) if next_checkpoint is not None else None
                    next_runs_total = int(next_state["runs"]) if next_state else final_runs
                    next_wickets_total = int(next_state["wickets"]) if next_state else final_wickets
                    next_overs_value = int(next_checkpoint) if next_state else (
                        final_balls // max(1, balls_per_over)
                    )
                    cov["checkpoint_states"] += 1
                    overs_remaining = max(0, (50 if fmt == "ODI" else 20) - checkpoint)
                    legal_remaining = max(0, overs_remaining * balls_per_over)
                    required_rate = ((target - state["runs"]) * balls_per_over / legal_remaining) if is_chase and legal_remaining else 0.0
                    states.append({
                        "match_id": normalized["match_id"], "date": normalized["date"],
                        "format": fmt, "gender": normalized["gender"],
                        "competition": normalized["competition"], "season": season,
                        "venue": venue, "batting_team": batting, "bowling_team": bowling,
                        "innings": innings_no, "checkpoint": checkpoint,
                        "runs": state["runs"], "wickets": state["wickets"],
                        "run_rate": state["runs"] * balls_per_over / max(1, state["legal_balls"]),
                        "overs_remaining": overs_remaining,
                        "target": target, "runs_required": max(0, target - state["runs"]) if is_chase else 0,
                        "required_rate": required_rate,
                        "toss_winner_batting": int(toss_winner == batting) if toss_winner in teams else -1,
                        "toss_decision": toss_decision,
                        "next_checkpoint_runs": next_runs_total,
                        "next_checkpoint_wickets": next_wickets_total,
                        "next_checkpoint_overs": next_overs_value,
                        "runs_to_next_checkpoint": max(0, next_runs_total - state["runs"]),
                        "wickets_to_next_checkpoint": max(0, next_wickets_total - state["wickets"]),
                        "next_checkpoint_is_terminal": int(next_state is None),
                        "final_innings_runs": final_runs, "final_innings_wickets": final_wickets,
                        "final_innings_legal_balls": final_balls,
                        "batting_team_won": batting_won,
                        "first_innings_total": first_total,
                        **context_features,
                    })
        archive_report[archive_name] = {
            "label": label,
            "json_files": sum(1 for n in archive.namelist() if n.lower().endswith(".json")),
            "accepted_matches": accepted_files,
        }
    coverage_rows = []
    for (fmt, gender, competition, team), item in sorted(coverage.items()):
        coverage_rows.append({
            "format": fmt, "gender": gender, "competition": competition, "team": team,
            "matches": len(item["matches"]), "innings": item["innings"],
            "deliveries": item["deliveries"], "seasons": sorted(item["seasons"]),
            "venues": sorted(item["venues"]), "opponents": sorted(item["opponents"]),
            "checkpoint_states": item["checkpoint_states"],
            "first_date": item["first_date"], "last_date": item["last_date"],
        })
    player_pattern_rows = []
    for key, values in sorted(player_patterns.items()):
        fmt, gender, competition, venue, role, team, opponent, player = key
        player_pattern_rows.append({
            "format": fmt, "gender": gender, "competition": competition, "venue": venue,
            "role": role, "team": team, "opponent": opponent, "player": player, **values,
        })
    return states, {
        "source": "Cricsheet official JSON", "license": "ODC-BY 1.0",
        "player_patterns": player_pattern_rows,
        "coverage_rows": coverage_rows, "coverage_team_competition_rows": len(coverage_rows),
        "scenario_states": len(states), "archives": archive_report,
        "note": "Coverage reflects only completed, in-scope Cricsheet matches with valid innings; sparse team/opponent/venue cells require hierarchical backoff.",
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--matches", default="/tmp/advanced_training_matches.json")
    parser.add_argument("--states", default="/tmp/checkpoint_states.json")
    parser.add_argument("--coverage", default="/tmp/checkpoint_coverage.json")
    args = parser.parse_args()
    matches = json.loads(Path(args.matches).read_text(encoding="utf-8"))
    states, report = build_checkpoint_dataset(matches)
    Path(args.states).write_text(json.dumps(states, ensure_ascii=False), encoding="utf-8")
    Path(args.coverage).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"CHECKPOINT_STATES={len(states)}")
    print(f"TEAM_COMPETITION_COVERAGE_ROWS={len(report['coverage_rows'])}")
    print(f"CHECKPOINT_COVERAGE={args.coverage}")


if __name__ == "__main__":
    main()
