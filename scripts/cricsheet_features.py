"""Leakage-safe feature extraction for scoped Cricsheet ball-by-ball matches.

This module is research-only: it does not change production inference or artifacts.
It accepts only International ODI, International T20, and explicitly allowlisted
T20 leagues. Test and domestic one-day matches are rejected.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from statistics import mean

try:
    from scripts.team_identity import canonical_team_name, history_team_key
except ModuleNotFoundError as exc:
    if exc.name != "scripts":
        raise
    from team_identity import canonical_team_name, history_team_key


BOWLER_CREDITED_WICKETS = {
    "bowled", "caught", "caught and bowled", "lbw", "stumped", "hit wicket",
}
PHASE_NAMES = ("powerplay", "middle", "death")


def _int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _phase(over_number, match_format):
    if match_format == "ODI":
        if over_number < 10:
            return "powerplay"
        if over_number < 40:
            return "middle"
        return "death"
    if match_format == "THE_HUNDRED":
        if over_number < 5:
            return "powerplay"
        if over_number < 15:
            return "middle"
        return "death"
    if over_number < 6:
        return "powerplay"
    if over_number < 15:
        return "middle"
    return "death"


def _new_phase():
    return {
        "runs": 0, "wickets": 0, "legal_balls": 0,
        "dots": 0, "boundaries": 0,
    }


def extract_innings_summary(innings, match_format, balls_per_over=6):
    """Summarize one innings without discarding delivery-level distinctions."""
    batting_team = canonical_team_name(innings.get("team") or "")
    overs = innings.get("overs") or []
    result = {
        "batting_team": batting_team,
        "runs": 0, "wickets": 0, "legal_balls": 0,
        "extras": 0, "fours": 0, "sixes": 0, "dots": 0,
        "extras_by_type": {"wides": 0, "noballs": 0, "byes": 0, "legbyes": 0, "penalty": 0},
        "bowler_runs_conceded": 0, "bowler_legal_balls": 0,
        "bowler_dots": 0, "bowler_wickets": 0, "bowler_boundaries": 0,
        "phases": {name: _new_phase() for name in PHASE_NAMES},
        "batters": {}, "bowlers": {}, "partnerships": [],
    }
    partnership_runs = 0
    partnership_balls = 0

    for over in overs:
        over_number = _int(over.get("over"))
        phase_name = _phase(over_number, match_format)
        phase = result["phases"][phase_name]
        for delivery in over.get("deliveries") or []:
            runs = delivery.get("runs") or {}
            extras = delivery.get("extras") or {}
            batter = str(delivery.get("batter") or "")
            bowler = str(delivery.get("bowler") or "")
            batter_runs = _int(runs.get("batter"))
            total_runs = _int(runs.get("total"))
            extras_runs = _int(runs.get("extras"))
            wides = _int(extras.get("wides")) > 0
            no_balls = _int(extras.get("noballs", extras.get("no_balls"))) > 0
            byes = _int(extras.get("byes"))
            legbyes = _int(extras.get("legbyes"))
            penalty = _int(extras.get("penalty"))
            legal = not wides and not no_balls
            bowler_conceded = max(0, total_runs - byes - legbyes - penalty)
            wickets = delivery.get("wickets") or []
            credited = sum(
                1 for wicket in wickets
                if str(wicket.get("kind") or "").casefold() in BOWLER_CREDITED_WICKETS
            )
            boundary = batter_runs in (4, 6)

            result["runs"] += total_runs
            result["wickets"] += len(wickets)
            result["extras"] += extras_runs
            result["extras_by_type"]["wides"] += _int(extras.get("wides"))
            result["extras_by_type"]["noballs"] += _int(extras.get("noballs", extras.get("no_balls")))
            result["extras_by_type"]["byes"] += byes
            result["extras_by_type"]["legbyes"] += legbyes
            result["extras_by_type"]["penalty"] += penalty
            result["fours"] += int(batter_runs == 4)
            result["sixes"] += int(batter_runs == 6)
            result["dots"] += int(legal and total_runs == 0)
            if legal:
                result["legal_balls"] += 1
            result["bowler_runs_conceded"] += bowler_conceded
            result["bowler_legal_balls"] += int(legal)
            result["bowler_dots"] += int(legal and total_runs == 0)
            result["bowler_wickets"] += credited
            result["bowler_boundaries"] += int(boundary)

            phase["runs"] += total_runs
            phase["wickets"] += len(wickets)
            phase["legal_balls"] += int(legal)
            phase["dots"] += int(legal and total_runs == 0)
            phase["boundaries"] += int(boundary)

            batter_row = result["batters"].setdefault(
                batter, {"runs": 0, "balls": 0, "fours": 0, "sixes": 0, "dots": 0, "dismissals": 0}
            )
            batter_row["runs"] += batter_runs
            batter_row["balls"] += int(not wides)
            batter_row["fours"] += int(batter_runs == 4)
            batter_row["sixes"] += int(batter_runs == 6)
            batter_row["dots"] += int(not wides and total_runs == 0)

            bowler_row = result["bowlers"].setdefault(
                bowler, {"runs_conceded": 0, "legal_balls": 0, "dots": 0, "wickets": 0, "boundaries": 0}
            )
            bowler_row["runs_conceded"] += bowler_conceded
            bowler_row["legal_balls"] += int(legal)
            bowler_row["dots"] += int(legal and total_runs == 0)
            bowler_row["wickets"] += credited
            bowler_row["boundaries"] += int(boundary)

            partnership_runs += total_runs
            partnership_balls += int(legal)
            if wickets:
                for wicket in wickets:
                    dismissed = str(wicket.get("player_out") or "")
                    if dismissed in result["batters"]:
                        result["batters"][dismissed]["dismissals"] += 1
                result["partnerships"].append({
                    "runs": partnership_runs,
                    "legal_balls": partnership_balls,
                    "wickets_fallen": len(wickets),
                })
                partnership_runs = 0
                partnership_balls = 0

    if partnership_runs or partnership_balls:
        result["partnerships"].append({
            "runs": partnership_runs,
            "legal_balls": partnership_balls,
            "wickets_fallen": 0,
        })

    denominator = result["legal_balls"] / max(1, balls_per_over)
    result["run_rate"] = result["runs"] / denominator if denominator else None
    result["overs_faced"] = result["legal_balls"] / max(1, balls_per_over)
    result["bowling_economy"] = (
        result["bowler_runs_conceded"] / (result["bowler_legal_balls"] / max(1, balls_per_over))
        if result["bowler_legal_balls"] else None
    )
    return result


def extract_match_summary(payload, match_id="", source_competition=None, allowed_leagues=()):
    """Normalize one Cricsheet JSON match; return None when outside locked scope."""
    if not isinstance(payload, dict):
        return None
    info = payload.get("info") or {}
    raw_format = str(info.get("match_type") or "").strip().upper()
    team_type = str(info.get("team_type") or "").strip().casefold()
    gender = str(info.get("gender") or "").strip().casefold()
    teams = [canonical_team_name(team) for team in (info.get("teams") or [])]
    if len(teams) != 2 or not gender or not all(teams):
        return None

    event = info.get("event") or {}
    event_name = str(event.get("name") or "").strip()
    competition = str(source_competition or event_name).strip()
    if raw_format == "ODI" and team_type == "international":
        model_format = "ODI"
    elif raw_format in {"T20", "IT20"} and team_type == "international":
        model_format = "T20I"
    elif team_type == "club" and competition.casefold() == "the hundred" and raw_format in {"T20", "100", "HUNDRED"}:
        model_format = "THE_HUNDRED"
    elif raw_format == "T20" and team_type == "club":
        allowed = {str(name).strip().casefold() for name in allowed_leagues}
        if not competition or competition.casefold() not in allowed:
            return None
        model_format = "T20_LEAGUE"
    else:
        return None

    dates = info.get("dates") or []
    match_date = str(dates[0]) if dates else ""
    try:
        date.fromisoformat(match_date)
    except ValueError:
        return None

    outcome = info.get("outcome") or {}
    winner = canonical_team_name(outcome.get("winner") or outcome.get("eliminator") or "")
    if winner not in teams:
        return None

    innings = []
    balls_per_over = _int(info.get("balls_per_over"), 6) or 6
    for raw_innings in payload.get("innings") or []:
        if raw_innings.get("super_over"):
            continue
        summary = extract_innings_summary(raw_innings, model_format, balls_per_over)
        summary["bowling_team"] = next((team for team in teams if team != summary["batting_team"]), "")
        innings.append(summary)
    if not innings:
        return None

    if model_format == "ODI":
        competition = "International ODI"
    elif model_format == "T20I":
        competition = "International T20"

    toss = info.get("toss") or {}
    toss_winner = canonical_team_name(toss.get("winner") or "")
    venue_raw = str(info.get("venue") or "")
    venue = venue_raw.split(",")[0].strip()
    venue_registry = (info.get("registry") or {}).get("venues") or {}
    return {
        "match_id": str(match_id or payload.get("meta", {}).get("match_id") or ""),
        "date": match_date,
        "format": model_format,
        "source_match_type": raw_format,
        "team_type": team_type,
        "gender": gender,
        "competition": competition or model_format,
        "teams": [str(team) for team in teams],
        "winner": str(winner),
        "venue": venue,
        "venue_id": venue_registry.get(venue_raw),
        "venue_raw": venue_raw,
        "city": str(info.get("city") or ""),
        "season": str(info.get("season") or ""),
        "balls_per_over": balls_per_over,
        "toss_winner": toss_winner,
        "toss_decision": str(toss.get("decision") or ""),
        "players": info.get("players") or {},
        "innings": innings,
    }


def _team_match_stats(match, team):
    batting = [inn for inn in match["innings"] if inn["batting_team"] == team]
    bowling = [inn for inn in match["innings"] if inn["bowling_team"] == team]
    bat_runs = sum(x["runs"] for x in batting)
    bat_balls = sum(x["legal_balls"] for x in batting)
    wickets_lost = sum(x["wickets"] for x in batting)
    bowl_runs = sum(x["bowler_runs_conceded"] for x in bowling)
    bowl_balls = sum(x["bowler_legal_balls"] for x in bowling)
    bowl_wickets = sum(x["bowler_wickets"] for x in bowling)
    bowl_dots = sum(x["bowler_dots"] for x in bowling)
    bowl_boundaries = sum(x["bowler_boundaries"] for x in bowling)
    partnerships = [
        partnership
        for innings in batting
        for partnership in innings.get("partnerships", [])
    ]
    balls_per_over = max(1, int(match.get("balls_per_over") or 6))
    partnership_run_rates = [
        partnership["runs"] / (partnership["legal_balls"] / balls_per_over)
        for partnership in partnerships if partnership.get("legal_balls", 0) > 0
    ]
    extras_by_type = {
        key: sum(innings["extras_by_type"].get(key, 0) for innings in bowling)
        for key in ("wides", "noballs", "byes", "legbyes", "penalty")
    }
    bowling_overs = bowl_balls / balls_per_over if bowl_balls else 0

    player_batters = {}
    for innings in batting:
        for name, stats in innings["batters"].items():
            aggregate = player_batters.setdefault(
                name, {"runs": 0, "balls": 0, "fours": 0, "sixes": 0, "dots": 0}
            )
            for key in aggregate:
                aggregate[key] += stats.get(key, 0)
    player_bowlers = {}
    for innings in bowling:
        for name, stats in innings["bowlers"].items():
            aggregate = player_bowlers.setdefault(
                name, {"runs_conceded": 0, "legal_balls": 0, "dots": 0, "wickets": 0, "boundaries": 0}
            )
            for key in aggregate:
                aggregate[key] += stats.get(key, 0)

    batter_runs_total = sum(player["runs"] for player in player_batters.values())
    batter_balls_total = sum(player["balls"] for player in player_batters.values())
    batter_boundaries = sum(player["fours"] + player["sixes"] for player in player_batters.values())
    batter_dots = sum(player["dots"] for player in player_batters.values())
    batter_strike_rates = [
        player["runs"] * 100.0 / player["balls"]
        for player in player_batters.values() if player["balls"] >= 5
    ]
    batter_boundary_rates = [
        (player["fours"] + player["sixes"]) / player["balls"]
        for player in player_batters.values() if player["balls"] >= 5
    ]
    bowler_economies = [
        player["runs_conceded"] / (player["legal_balls"] / balls_per_over)
        for player in player_bowlers.values() if player["legal_balls"] >= 2 * balls_per_over
    ]
    result = {
        "runs": bat_runs,
        "legal_balls": bat_balls,
        "wickets_lost": wickets_lost,
        "run_rate": bat_runs / (bat_balls / balls_per_over) if bat_balls else None,
        "bowling_economy": bowl_runs / (bowl_balls / balls_per_over) if bowl_balls else None,
        "bowling_wickets": bowl_wickets,
        "bowling_dot_rate": bowl_dots / bowl_balls if bowl_balls else None,
        "bowling_boundary_rate": bowl_boundaries / bowl_balls if bowl_balls else None,
        "player_batting_strike_rate": (
            batter_runs_total * 100.0 / batter_balls_total if batter_balls_total else None
        ),
        "player_batting_boundary_rate": (
            batter_boundaries / batter_balls_total if batter_balls_total else None
        ),
        "player_batting_dot_rate": (
            batter_dots / batter_balls_total if batter_balls_total else None
        ),
        "player_top_batter_runs": max(
            (player["runs"] for player in player_batters.values()), default=None
        ),
        "player_top_batter_strike_rate": max(batter_strike_rates, default=None),
        "player_top_batter_boundary_rate": max(batter_boundary_rates, default=None),
        "player_top_bowler_wickets": max(
            (player["wickets"] for player in player_bowlers.values()), default=None
        ),
        "player_top_bowler_economy": min(bowler_economies, default=None),
        "player_bowling_player_count": len(player_bowlers) or None,
        "partnership_count": len(partnerships) or None,
        "partnership_runs_avg": _avg(partnerships, "runs"),
        "partnership_top_runs": max(
            (partnership["runs"] for partnership in partnerships), default=None
        ),
        "partnership_run_rate_avg": mean(partnership_run_rates) if partnership_run_rates else None,
        "bowling_extras_per_6": (
            sum(extras_by_type.values()) / bowling_overs if bowling_overs else None
        ),
        "bowling_wides_per_6": (
            extras_by_type["wides"] / bowling_overs if bowling_overs else None
        ),
        "bowling_no_balls_per_6": (
            extras_by_type["noballs"] / bowling_overs if bowling_overs else None
        ),
        "bowling_byes_legbyes_per_6": (
            (extras_by_type["byes"] + extras_by_type["legbyes"]) / bowling_overs
            if bowling_overs else None
        ),
    }
    for phase in PHASE_NAMES:
        phase_rows = [inn["phases"][phase] for inn in batting]
        phase_runs = sum(x["runs"] for x in phase_rows)
        phase_balls = sum(x["legal_balls"] for x in phase_rows)
        result[f"{phase}_run_rate"] = phase_runs / (phase_balls / balls_per_over) if phase_balls else None
        result[f"{phase}_wickets"] = sum(x["wickets"] for x in phase_rows)
    return result


def _avg(rows, key):
    values = [row.get(key) for row in rows if row.get(key) is not None]
    return mean(values) if values else None


def _history_features(prefix, rows):
    recent5, recent10 = rows[-5:], rows[-10:]
    result = {
        f"{prefix}_win_rate_5": _avg(recent5, "win"),
        f"{prefix}_win_rate_10": _avg(recent10, "win"),
    }
    stat_keys = (
        "runs", "wickets_lost", "run_rate", "bowling_economy",
        "bowling_wickets", "bowling_dot_rate", "bowling_boundary_rate",
        "powerplay_run_rate", "middle_run_rate", "death_run_rate",
        "powerplay_wickets", "middle_wickets", "death_wickets",
        "player_batting_strike_rate", "player_batting_boundary_rate",
        "player_batting_dot_rate", "player_top_batter_runs",
        "player_top_batter_strike_rate", "player_top_batter_boundary_rate",
        "player_top_bowler_wickets", "player_top_bowler_economy",
        "player_bowling_player_count", "partnership_count",
        "partnership_runs_avg", "partnership_top_runs", "partnership_run_rate_avg",
        "bowling_extras_per_6", "bowling_wides_per_6",
        "bowling_no_balls_per_6", "bowling_byes_legbyes_per_6",
    )
    for key in stat_keys:
        result[f"{prefix}_{key}_10"] = _avg(recent10, key)
    result[f"{prefix}_chase_win_rate_10"] = _avg(
        [row for row in recent10 if row.get("chase_win") is not None], "chase_win"
    )
    result[f"{prefix}_bat_first_win_rate_10"] = _avg(
        [row for row in recent10 if row.get("bat_first_win") is not None], "bat_first_win"
    )
    return result


def _recency_features(prefix, rows, current_date):
    current = date.fromisoformat(current_date)
    previous_dates = [
        date.fromisoformat(row["date"]) for row in rows if row.get("date")
    ]
    if not previous_dates:
        return {
            f"{prefix}_days_since_last_match": None,
            f"{prefix}_matches_last_7_days": 0,
            f"{prefix}_matches_last_30_days": 0,
        }
    deltas = [(current - previous).days for previous in previous_dates]
    return {
        f"{prefix}_days_since_last_match": deltas[-1],
        f"{prefix}_matches_last_7_days": sum(1 for days in deltas if 0 < days <= 7),
        f"{prefix}_matches_last_30_days": sum(1 for days in deltas if 0 < days <= 30),
    }



def _time_window_features(prefix, rows, current_date):
    """Separate recent form from long-run record using strictly pre-match dates."""
    current = date.fromisoformat(current_date)
    windows = (("3m", 90), ("6m", 180), ("9m", 270), ("12m", 365), ("2y", 730), ("3y", 1095), ("5y", 1825))
    result = {}
    metrics = ("win", "run_rate", "bowling_economy", "bowling_wickets",
               "death_run_rate", "wickets_lost")
    dated = [(row, date.fromisoformat(row["date"])) for row in rows if row.get("date")]
    for label, days in windows:
        selected = [row for row, row_date in dated if 0 < (current - row_date).days <= days]
        result[f"{prefix}_matches_{label}"] = len(selected)
        for metric in metrics:
            result[f"{prefix}_{metric}_{label}"] = _avg(selected, metric)
    return result


def _window_average(rows, field, current_date, days):
    current = date.fromisoformat(current_date)
    selected = [
        row for row in rows
        if row.get("date") and 0 < (current - date.fromisoformat(row["date"])).days <= days
    ]
    return _avg(selected, field)


def build_chronological_training_rows(matches, k_factor=24.0):
    """Create pre-match features; matches on the same date cannot leak results."""
    by_date = defaultdict(list)
    for match in matches:
        if isinstance(match, dict) and match.get("winner") and match.get("date"):
            by_date[match["date"]].append(match)

    team_history = defaultdict(list)
    competition_history = defaultdict(list)
    venue_history = defaultdict(list)
    venue_team_history = defaultdict(list)
    scoring_environment = defaultdict(list)
    head_to_head = defaultdict(list)
    ratings = defaultdict(lambda: 1500.0)
    output = []

    for match_date in sorted(by_date):
        daily = by_date[match_date]
        pending_updates = []
        for match in daily:
            fmt, gender = match["format"], match["gender"]
            team1, team2 = match["teams"]
            key1, key2 = history_team_key(team1), history_team_key(team2)
            if not key1 or not key2 or key1 == key2:
                continue
            scope = (fmt, gender)
            p1 = 1.0 / (1.0 + 10.0 ** (max(-1600.0, min(1600.0, ratings[(*scope, key2)] - ratings[(*scope, key1)])) / 400.0))
            actual = int(match["winner"] == team1)
            pair = tuple(sorted((key1, key2)))
            venue_key = (fmt, gender, str(match.get("venue") or "").casefold())
            comp1 = (fmt, gender, match.get("competition", ""), key1)
            comp2 = (fmt, gender, match.get("competition", ""), key2)
            history1 = team_history[(*scope, key1)]
            history2 = team_history[(*scope, key2)]
            comp_rows1 = competition_history[comp1]
            comp_rows2 = competition_history[comp2]

            row = {
                "match_id": match.get("match_id", ""),
                "match_date": match_date,
                "format": fmt,
                "gender": gender,
                "competition": match.get("competition", ""),
                "venue": match.get("venue", ""),
                "team1": team1,
                "team2": team2,
                "team1_elo": ratings[(*scope, key1)],
                "team2_elo": ratings[(*scope, key2)],
                "toss_winner_team1": (
                    int(match.get("toss_winner") == team1)
                    if match.get("toss_winner") in (team1, team2) else None
                ),
                "toss_decision": match.get("toss_decision") or "unknown",
                "h2h_team1_win_rate_10": (
                    _avg(head_to_head[(fmt, gender, pair)][-10:], "team1_win")
                    if key1 == pair[0] else
                    (1.0 - _avg(head_to_head[(fmt, gender, pair)][-10:], "team1_win")
                     if head_to_head[(fmt, gender, pair)] else None)
                ),
                "venue_first_innings_runs_avg_10": _avg(venue_history[venue_key][-10:], "first_innings_runs"),
                "venue_bat_first_win_rate_10": _avg(venue_history[venue_key][-10:], "bat_first_win"),
                "venue_team1_win_rate_10": _avg(venue_team_history[(*venue_key, key1)][-10:], "win"),
                "venue_team2_win_rate_10": _avg(venue_team_history[(*venue_key, key2)][-10:], "win"),
            }
            row.update(_history_features("team1", history1))
            row.update(_history_features("team2", history2))
            row.update(_history_features("team1_comp", comp_rows1))
            row.update(_history_features("team2_comp", comp_rows2))
            row.update(_time_window_features("team1", history1, match_date))
            row.update(_time_window_features("team2", history2, match_date))
            row.update(_time_window_features("team1_comp", comp_rows1, match_date))
            row.update(_time_window_features("team2_comp", comp_rows2, match_date))
            comp_environment = scoring_environment[(*scope, match.get("competition", ""))]
            format_environment = scoring_environment[(*scope, "__ALL_COMPETITIONS__")]
            for label, days in (("3m", 90), ("6m", 180), ("9m", 270), ("12m", 365), ("2y", 730), ("3y", 1095), ("5y", 1825)):
                row[f"competition_scoring_runs_{label}"] = _window_average(comp_environment, "first_innings_runs", match_date, days)
                row[f"competition_scoring_rate_{label}"] = _window_average(comp_environment, "first_innings_runs_per_100_balls", match_date, days)
                row[f"format_scoring_runs_{label}"] = _window_average(format_environment, "first_innings_runs", match_date, days)
                row[f"format_scoring_rate_{label}"] = _window_average(format_environment, "first_innings_runs_per_100_balls", match_date, days)
            row.update(_recency_features("team1", history1, match_date))
            row.update(_recency_features("team2", history2, match_date))
            row["target_team1_win"] = actual
            output.append(row)
            pending_updates.append((match, key1, key2, pair, venue_key, actual, p1))

        # Update ratings and histories only after every match on this date
        # has received its pre-match feature row.
        daily_elo_delta = defaultdict(float)
        for match, key1, key2, pair, venue_key, actual, p1 in pending_updates:
            fmt, gender = match["format"], match["gender"]
            scope = (fmt, gender)
            team1, team2 = match["teams"]
            stats1 = _team_match_stats(match, team1)
            stats2 = _team_match_stats(match, team2)
            first_batting_team = (
                match["innings"][0]["batting_team"] if match["innings"] else ""
            )
            team1_bat_first = team1 == first_batting_team
            team2_bat_first = team2 == first_batting_team
            record1 = {
                "win": actual,
                "bat_first_win": actual if team1_bat_first else None,
                "chase_win": actual if not team1_bat_first else None,
                **stats1, "date": match["date"],
            }
            record2 = {
                "win": 1 - actual,
                "bat_first_win": (1 - actual) if team2_bat_first else None,
                "chase_win": (1 - actual) if not team2_bat_first else None,
                **stats2, "date": match["date"],
            }
            team_history[(*scope, key1)].append(record1)
            team_history[(*scope, key2)].append(record2)
            competition_history[(fmt, gender, match.get("competition", ""), key1)].append(record1)
            competition_history[(fmt, gender, match.get("competition", ""), key2)].append(record2)
            h2h = head_to_head[(fmt, gender, pair)]
            h2h.append({"team1_win": actual if key1 == pair[0] else 1 - actual})
            venue_innings = match["innings"][0] if match["innings"] else {}
            venue_history[venue_key].append({
                "first_innings_runs": venue_innings.get("runs"),
                "bat_first_win": int(match["winner"] == venue_innings.get("batting_team")),
            })
            venue_team_history[(*venue_key, key1)].append({"win": actual})
            venue_team_history[(*venue_key, key2)].append({"win": 1 - actual})
            first_balls = int(venue_innings.get("legal_balls") or 0)
            environment_record = {
                "date": match["date"],
                "first_innings_runs": venue_innings.get("runs"),
                "first_innings_runs_per_100_balls": (
                    float(venue_innings.get("runs") or 0) * 100.0 / first_balls if first_balls else None
                ),
            }
            scoring_environment[(*scope, match.get("competition", ""))].append(environment_record)
            scoring_environment[(*scope, "__ALL_COMPETITIONS__")].append(environment_record)
            expected2 = 1.0 - p1
            daily_elo_delta[(*scope, key1)] += k_factor * (actual - p1)
            daily_elo_delta[(*scope, key2)] += k_factor * ((1 - actual) - expected2)
        for key, delta in daily_elo_delta.items():
            ratings[key] += delta

    return output
