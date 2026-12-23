"""Download the official Cricsheet JSON archives for Cricket AI Pro's locked scope.

Cricsheet data is published under ODC-BY 1.0; attribution is required.
This script downloads historical training data only. It never adds fixtures.
"""
from __future__ import annotations

import argparse
import io
import json
import time
from collections import Counter
from pathlib import Path
from zipfile import BadZipFile, ZipFile

import requests

try:
    from scripts.cricsheet_features import extract_match_summary
except ModuleNotFoundError as exc:
    if exc.name != "scripts":
        raise
    from cricsheet_features import extract_match_summary


ROOT = Path(__file__).resolve().parents[1]
SCOPE_PATH = ROOT / "data" / "model_scope.json"
BASE_URL = "https://cricsheet.org/downloads/"
MAX_ARCHIVE_BYTES = 100 * 1024 * 1024


def load_scope():
    return json.loads(SCOPE_PATH.read_text(encoding="utf-8"))


def fetch_archive(archive_name, attempts=5):
    if "/" in archive_name or not archive_name.endswith(".zip"):
        raise ValueError(f"Invalid Cricsheet archive name: {archive_name!r}")
    last_error = None
    for attempt in range(max(1, int(attempts))):
        try:
            response = requests.get(BASE_URL + archive_name, timeout=(20, 180))
            response.raise_for_status()
            if len(response.content) > MAX_ARCHIVE_BYTES:
                raise ValueError(f"Archive unexpectedly large: {archive_name}")
            archive = ZipFile(io.BytesIO(response.content))
            bad_member = archive.testzip()
            if bad_member:
                raise BadZipFile(f"Corrupt ZIP member {bad_member!r} in {archive_name}")
            return archive
        except (requests.RequestException, BadZipFile) as exc:
            last_error = exc
            if attempt + 1 >= max(1, int(attempts)):
                break
            # Cricsheet may transiently return an incomplete/HTML response while
            # archives are being refreshed. Retry before failing the research run.
            time.sleep(2 ** attempt)
    raise ValueError(
        f"Could not download a valid Cricsheet archive after {attempts} attempts: {archive_name}"
    ) from last_error


def collect_matches():
    scope = load_scope()
    league_archives = scope["existing_t20_leagues"]
    allowed_leagues = set(league_archives)
    sources = [
        ("ODI International", scope["formats"]["odi"]["source_archive"], None),
        ("T20 International", scope["formats"]["t20_international"]["source_archive"], None),
    ]
    sources.extend(
        (competition, archive_name, competition)
        for competition, archive_name in league_archives.items()
    )

    matches = []
    report = {
        "source": "Cricsheet official JSON",
        "license": "Open Data Commons Attribution License 1.0",
        "source_url": "https://cricsheet.org/",
        "attribution": "Cricsheet (https://cricsheet.org/), data licensed under ODC-BY 1.0.",
        "archives": {},
        "accepted_by_format": {},
        "accepted_by_competition": {},
        "rejected_out_of_scope_or_invalid": 0,
        "uncovered_existing_competitions": scope.get(
            "observed_current_t20_competitions_without_verified_cricsheet_archive", []
        ),
    }
    seen = set()

    for label, archive_name, source_competition in sources:
        archive = fetch_archive(archive_name)
        accepted = 0
        json_files = [name for name in archive.namelist() if name.casefold().endswith(".json")]
        for name in sorted(json_files):
            try:
                payload = json.loads(archive.read(name).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError(f"Invalid match JSON in {archive_name}:{name}") from exc
            match = extract_match_summary(
                payload,
                match_id=Path(name).stem,
                source_competition=source_competition,
                allowed_leagues=allowed_leagues,
            )
            if match is None:
                report["rejected_out_of_scope_or_invalid"] += 1
                continue
            match["data_source"] = "Cricsheet"
            match["source_archive"] = archive_name
            identity = (
                match["match_id"], match["date"], tuple(match["teams"]),
                match["format"], match["competition"],
            )
            if identity in seen:
                continue
            seen.add(identity)
            matches.append(match)
            accepted += 1
        report["archives"][archive_name] = {
            "label": label,
            "json_files": len(json_files),
            "accepted_matches": accepted,
        }
        print(f"CRICSHEET_ARCHIVE {archive_name}: json={len(json_files)} accepted={accepted}")

    matches.sort(key=lambda item: (item["date"], item["match_id"]))
    report["accepted_by_format"] = dict(Counter(item["format"] for item in matches))
    report["accepted_by_competition"] = dict(Counter(item["competition"] for item in matches))
    report["total_matches"] = len(matches)
    return matches, report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="/tmp/advanced_training_matches.json")
    parser.add_argument("--report", default="/tmp/advanced_training_coverage.json")
    args = parser.parse_args()

    matches, report = collect_matches()
    if not matches:
        raise SystemExit("No in-scope Cricsheet matches were accepted.")
    output_path = Path(args.output)
    report_path = Path(args.report)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(matches, ensure_ascii=False), encoding="utf-8")
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print("CRICSHEET_TOTAL_MATCHES=" + str(report["total_matches"]))
    print("CRICSHEET_FORMAT_COVERAGE=" + json.dumps(report["accepted_by_format"], sort_keys=True))
    print("CRICSHEET_UNCOVERED_CURRENT_T20=" + json.dumps(report["uncovered_existing_competitions"]))
    print("CRICSHEET_OUTPUT=" + str(output_path))


if __name__ == "__main__":
    main()
