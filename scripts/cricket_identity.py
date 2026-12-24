"""Canonical match identity resolution for the checkpoint scenario model.

Resolve API team, format, competition and venue labels before model inference.
Unknown venue labels are preserved as normalized identities so new grounds do not
silently disable inference; only genuinely missing identity fields are reported.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

try:
    from scripts.team_identity import canonical_team_name
    from scripts.prediction_formats import match_type
except ModuleNotFoundError as exc:
    if exc.name != "scripts":
        raise
    from team_identity import canonical_team_name
    from prediction_formats import match_type

ROOT = Path(__file__).resolve().parents[1]
GROUND_REGISTRY_PATH = ROOT / "data" / "grounds.json"

# The aliases are data, not model parameters. Registry edits never trigger retraining.
COMPETITION_REGISTRY_PATH = ROOT / "data" / "competition_aliases.json"
try:
    _COMPETITION_REGISTRY = json.loads(COMPETITION_REGISTRY_PATH.read_text(encoding="utf-8"))
except (OSError, ValueError):
    _COMPETITION_REGISTRY = {"competitions": {}}
_COMPETITIONS = _COMPETITION_REGISTRY.get("competitions") or {}
LEAGUE_INDEX = {
    re.sub(r"[^a-z0-9]+", " ", str(alias).casefold()).strip(): canonical
    for canonical, metadata in _COMPETITIONS.items()
    for alias in (metadata.get("aliases") or [canonical])
    if re.sub(r"[^a-z0-9]+", " ", str(alias).casefold()).strip()
}
WOMEN_ONLY_COMPETITIONS = {
    re.sub(r"[^a-z0-9]+", " ", str(canonical).casefold()).strip()
    for canonical, metadata in _COMPETITIONS.items()
    if metadata.get("gender") == "female"
}
TEAM_COMPETITION_PATH = ROOT / "data" / "team_competitions.json"
try:
    _TEAM_COMPETITION_DATA = json.loads(TEAM_COMPETITION_PATH.read_text(encoding="utf-8"))
except (OSError, ValueError):
    _TEAM_COMPETITION_DATA = {"teams": []}
def _team_registry_key(value: Any) -> str:
    tokens = re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).split()
    tokens = [token for token in tokens if token not in {"women", "woman", "female", "men", "male"}]
    if tokens and tokens[-1] == "w":
        tokens.pop()
    return " ".join(tokens)


TEAM_COMPETITION_INDEX: dict[tuple[str, str], set[str]] = {}
for item in _TEAM_COMPETITION_DATA.get("teams", []):
    team_key = _team_registry_key(item.get("team"))
    gender_key = str(item.get("gender") or "male").casefold()
    competition_name = str(item.get("competition") or "").strip()
    if team_key and competition_name:
        TEAM_COMPETITION_INDEX.setdefault((team_key, gender_key), set()).add(competition_name)

INTERNATIONAL_TEAMS = {
    "afghanistan", "australia", "bangladesh", "canada", "england", "hong kong",
    "india", "ireland", "italy", "kenya", "malaysia", "namibia", "nepal",
    "netherlands", "new zealand", "nigeria", "oman", "pakistan",
    "papua new guinea", "scotland", "singapore", "south africa", "sri lanka",
    "thailand", "uganda", "united arab emirates", "united states of america",
    "united states", "west indies", "zimbabwe", "jersey", "germany",
    "tanzania", "rwanda", "botswana", "malawi", "vanuatu", "fiji", "bermuda",
    "cayman islands", "guernsey", "isle of man", "kuwait", "qatar", "samoa",
    "mozambique", "philippines", "brazil", "uganda", "saudi arabia",
}

def _clean(value: Any) -> str:
    if isinstance(value, dict):
        value = (value.get("name") or value.get("team_name") or value.get("venue_name") or
                 value.get("ground_name") or value.get("title") or value.get("full_name") or
                 value.get("display_name") or value.get("short_name") or value.get("abbr") or value.get("code"))
    return re.sub(r"\s+", " ", str(value or "").strip())

def _norm(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", _clean(value).casefold()).strip()

def _competition_values(match: dict) -> list[str]:
    values = []
    for key in ("competition", "league", "tournament", "series", "event"):
        raw = match.get(key)
        if isinstance(raw, dict):
            for field in ("title", "name", "short_name", "shortName", "abbr", "code", "competition_name"):
                if raw.get(field):
                    values.append(_clean(raw[field]))
        elif raw:
            values.append(_clean(raw))
    for key in ("competition_name", "league_name", "tournament_name", "series_name", "event_name", "competition_title"):
        if match.get(key):
            values.append(_clean(match[key]))
    # Preserve order but avoid duplicate labels.
    return list(dict.fromkeys(value for value in values if value))

def _resolve_league(values: list[str]) -> str:
    for value in values:
        key = _norm(value)
        if not key:
            continue
        if key in LEAGUE_INDEX:
            return LEAGUE_INDEX[key]
        # Full names may include season/sponsor suffixes; abbreviations require
        # token boundaries to avoid accidental substring matches.
        for alias_key, canonical in sorted(LEAGUE_INDEX.items(), key=lambda item: -len(item[0])):
            if len(alias_key) <= 5:
                matched = re.search(r"(?<![a-z0-9])" + re.escape(alias_key) + r"(?![a-z0-9])", key)
            else:
                matched = alias_key in key
            if matched:
                return canonical
    return ""

def _resolve_team_competition(teams: list[str], gender: str) -> str:
    """Infer a league only when both fixture sides map to the same league."""
    if len(teams) != 2 or not all(teams):
        return ""
    mapped = []
    for team in teams:
        key = _team_registry_key(canonical_team_name(team))
        competitions = TEAM_COMPETITION_INDEX.get((key, gender), set())
        if len(competitions) != 1:
            return ""
        mapped.append(next(iter(competitions)))
    return mapped[0] if mapped[0] == mapped[1] else ""


def _league_category(competition: str) -> str:
    return str((_COMPETITIONS.get(competition) or {}).get("category") or "franchise_league")


def _format(match: dict, competition_values: list[str]) -> str:
    if any("the hundred" in _norm(value) or _norm(value) == "hundred" for value in competition_values):
        return "THE_HUNDRED"
    candidates = [
        match.get("format_str"), match.get("match_type"), match.get("format"),
        match.get("match_format"), match.get("matchType"), match.get("type"),
    ]
    for candidate in candidates:
        value = _clean(candidate)
        if not value:
            continue
        key = _norm(value)
        if "hundred" in key or "100 ball" in key or "100 balls" in key:
            return "THE_HUNDRED"
        parsed = match_type(value)
        if parsed == "ODI":
            return "ODI"
        if parsed == "T20":
            return "T20"
        if parsed == "T10":
            return "T10"
        if parsed == "Test":
            return "TEST"
    if any("the hundred" in _norm(value) for value in competition_values):
        return "THE_HUNDRED"
    return ""

def _team_values(match: dict) -> list[str]:
    def first(keys: tuple[str, ...]) -> str:
        for key in keys:
            value = _clean(match.get(key))
            if value:
                return value
        return ""
    team1 = first(("teama", "team_a", "team1", "team1_name", "teama_name", "home_team", "team_home", "home_team_name"))
    team2 = first(("teamb", "team_b", "team2", "team2_name", "teamb_name", "away_team", "team_away", "away_team_name"))
    return [team1, team2] if team1 and team2 else []


def _gender(match: dict, teams: list[str], competition_values: list[str]) -> str:
    text = " ".join([_clean(match.get("gender")), *teams, *competition_values]).casefold()
    canonical_competition = _resolve_league(competition_values)
    if canonical_competition and (_COMPETITIONS.get(canonical_competition) or {}).get("gender") == "female":
        return "female"
    if any(
        canonical in _norm(value)
        for canonical in WOMEN_ONLY_COMPETITIONS
        for value in competition_values
    ):
        return "female"
    return "female" if any(token in text for token in ("women", "woman", "female", "ladies")) else "male"

def _is_international_team(value: str) -> bool:
    tokens = [token for token in _norm(canonical_team_name(value)).split()
              if token not in {"women", "woman", "men", "male", "female"}]
    return " ".join(tokens) in INTERNATIONAL_TEAMS

def _venue_value(match: dict) -> str:
    for key in ("venue", "ground", "ground_name", "venue_name", "stadium", "stadium_name", "groundName", "venueName", "ground_title"):
        value = match.get(key)
        if isinstance(value, dict):
            for field in ("name", "ground", "venue", "title", "short_name", "ground_name", "venue_name"):
                if value.get(field):
                    return _clean(value[field])
        elif value:
            return _clean(value)
    return ""

def _ground_index() -> dict[str, str]:
    try:
        data = json.loads(GROUND_REGISTRY_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    candidates: dict[str, set[str]] = {}
    for ground in data.get("grounds", []):
        canonical = _clean(ground.get("name"))
        if not canonical:
            continue
        for label in (canonical, *(ground.get("aliases") or [])):
            key = _norm(label)
            if key:
                candidates.setdefault(key, set()).add(canonical)
    # Ambiguous aliases are intentionally omitted rather than mapped to an
    # arbitrary ground. The provider's full name is preserved as unknown.
    return {key: next(iter(names)) for key, names in candidates.items() if len(names) == 1}

GROUND_INDEX = _ground_index()

def resolve_ground_name(value: Any) -> tuple[str, str]:
    """Return canonical known ground or a stable normalized unknown-ground label."""
    raw = _clean(value)
    if not raw:
        return "", "missing"
    key = _norm(raw)
    if key in GROUND_INDEX:
        return GROUND_INDEX[key], "registered"
    # Provider often appends city/region after a canonical venue name.
    matches = [(alias, canonical) for alias, canonical in GROUND_INDEX.items()
               if key.startswith(alias + " ") or key.endswith(" " + alias)]
    unique = {canonical for _, canonical in matches}
    if len(unique) == 1:
        return next(iter(unique)), "registered_alias"
    # Unknown grounds remain usable model categories. Keep their source label,
    # whitespace-normalized, instead of rejecting the whole fixture.
    return raw, "unregistered_preserved"

def resolve_match_identity(match: dict) -> dict:
    """Resolve mandatory teams/format/ground plus competition context from API data."""
    competition_values = _competition_values(match)
    raw_teams = _team_values(match)
    teams = [canonical_team_name(team) for team in raw_teams]
    fmt_raw = _format(match, competition_values)
    gender = _gender(match, teams, competition_values)
    league = _resolve_league(competition_values) or _resolve_team_competition(teams, gender)
    venue, venue_status = resolve_ground_name(_venue_value(match))
    competition_text = next(iter(competition_values), "")
    comp_key = " ".join(_norm(value) for value in competition_values)
    if fmt_raw == "THE_HUNDRED" or league == "The Hundred":
        fmt, competition, competition_type = "THE_HUNDRED", "The Hundred", "franchise_league"
    elif fmt_raw == "T20":
        if league:
            fmt, competition, competition_type = "T20_LEAGUE", league, _league_category(league)
        elif len(teams) == 2 and all(_is_international_team(team) for team in teams):
            fmt, competition, competition_type = "T20I", "International T20", "international"
        elif any(token in comp_key for token in ("world cup", "icc", "asia cup", "international")):
            fmt, competition, competition_type = "T20I", "International T20", "international"
        elif competition_text:
            # Unknown competition is not mislabeled domestic. Route it through
            # the T20 league family with the provider's label and generic-format
            # history fallback; report its unverified identity to the UI.
            fmt, competition, competition_type = "T20_LEAGUE", competition_text, "unverified_t20_competition"
        else:
            fmt, competition, competition_type = "T20_LEAGUE", "Unclassified T20 Competition", "unverified_t20_competition"
    elif fmt_raw == "ODI":
        if len(teams) == 2 and all(_is_international_team(team) for team in teams):
            fmt, competition, competition_type = "ODI", "International ODI", "international"
        elif any(token in comp_key for token in ("world cup", "icc", "asia cup", "international")):
            fmt, competition, competition_type = "ODI", "International ODI", "international"
        else:
            # Domestic/other ODI identities remain ODI and use the broad ODI
            # profile fallback; they are not mislabeled as international.
            fmt = "ODI"
            competition = competition_text or "Unclassified ODI Competition"
            competition_type = "unverified_odi_competition"
    else:
        fmt, competition, competition_type = "", competition_text, "unsupported_format"
    missing = []
    if len(teams) != 2 or not all(teams) or _norm(teams[0]) == _norm(teams[1]):
        missing.append("teams")
    if not fmt:
        missing.append("format")
    if not venue:
        missing.append("ground")
    return {
        "teams": teams, "format": fmt, "competition": competition,
        "competition_type": competition_type, "competition_source": competition_text,
        "league_verified": bool(league), "gender": gender, "venue": venue,
        "venue_status": venue_status, "missing": missing,
        "ready": not missing,
    }
