"""Download the official Cricsheet JSON archives for Cricket AI Pro's locked scope.

Cricsheet data is published under ODC-BY 1.0; attribution is required.
This script downloads historical training data only. It never adds fixtures.
"""
from __future__ import annotations

import argparse
import io
import json
import hashlib
import os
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
MAX_ARCHIVE_BYTES = 512 * 1024 * 1024
ARCHIVE_CACHE_DIR = Path(os.environ.get("CRICSHEET_CACHE_DIR", "/tmp/cricsheet-cache"))


def load_scope():
    return json.loads(SCOPE_PATH.read_text(encoding="utf-8"))


def fetch_archive(archive_name, attempts=6):
    if "/" in archive_name or not archive_name.endswith(".zip"):
        raise ValueError(f"Invalid Cricsheet archive name: {archive_name!r}")
    ARCHIVE_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_path = ARCHIVE_CACHE_DIR / archive_name
    if cache_path.is_file():
        try:
            cached = ZipFile(cache_path)
            bad_member = cached.testzip()
            if not bad_member:
                print(f"CRICSHEET_CACHE_HIT {archive_name}")
                return cached
            cached.close()
        except BadZipFile:
            pass
        cache_path.unlink(missing_ok=True)

    last_error = None
    delays = (5, 15, 30, 60, 120, 180)
    for attempt in range(max(1, int(attempts))):
        response = None
        try:
            response = requests.get(
                BASE_URL + archive_name,
                timeout=(20, 180),
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                    ),
                    "Accept": "*/*",
                    "Accept-Language": "en-US,en;q=0.9",
                    "Accept-Encoding": "identity",
                    "Referer": "https://cricsheet.org/downloads/",
                },
            )
            if response.status_code == 415:
                preview = response.content[:240].decode("utf-8", errors="replace").replace("\\n", " ")
                raise ValueError(
                    "Cricsheet rejected the archive request with HTTP 415; "
                    f"content_type={response.headers.get('Content-Type')}, "
                    f"server={response.headers.get('Server')}, preview={preview!r}"
                )
            response.raise_for_status()
            if len(response.content) > MAX_ARCHIVE_BYTES:
                raise ValueError(f"Archive unexpectedly large: {archive_name}")
            if not response.content.startswith(b"PK"):
                preview = response.content[:120].decode("utf-8", errors="replace").replace("\n", " ")
                raise BadZipFile(
                    f"Cricsheet returned a non-ZIP response for {archive_name}: "
                    f"status={response.status_code}, content_type={response.headers.get('Content-Type')}, "
                    f"bytes={len(response.content)}, preview={preview!r}"
                )
            archive = ZipFile(io.BytesIO(response.content))
            bad_member = archive.testzip()
            if bad_member:
                raise BadZipFile(f"Corrupt ZIP member {bad_member!r} in {archive_name}")
            cache_path.write_bytes(response.content)
            return ZipFile(cache_path)
        except (requests.RequestException, BadZipFile) as exc:
            last_error = exc
            if attempt + 1 >= max(1, int(attempts)):
                break
            retry_after = 0
            if response is not None:
                try:
                    retry_after = int(response.headers.get("Retry-After", "0"))
                except (TypeError, ValueError):
                    retry_after = 0
            delay = max(retry_after, delays[min(attempt, len(delays) - 1)])
            print(f"CRICSHEET_RETRY {archive_name}: attempt={attempt + 1}/{attempts}, wait={delay}s, reason={type(exc).__name__}")
            time.sleep(delay)
    raise ValueError(
        f"Could not download a valid Cricsheet archive after {attempts} attempts: {archive_name}"
    ) from last_error


def collect_matches():
    scope = load_scope()
    league_archives = scope["existing_t20_leagues"]
    allowed_leagues = set(league_archives)
    # One official master ZIP is downloaded and retained; the allow-list below
    # filters it into the exact model scope without separate format downloads.
    sources = [("Cricsheet complete JSON history", scope.get("master_archive", "all_json.zip"), None)]

    matches = []
    report = {
        "source": "Cricsheet official JSON",
        "scope_sha256": hashlib.sha256(SCOPE_PATH.read_bytes()).hexdigest(),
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
        archive_path = ARCHIVE_CACHE_DIR / archive_name
        report["archives"][archive_name] = {
            "label": label,
            "json_files": len(json_files),
            "accepted_matches": accepted,
            "archive_bytes": archive_path.stat().st_size,
            "archive_sha256": hashlib.sha256(archive_path.read_bytes()).hexdigest(),
        }
        print(f"CRICSHEET_ARCHIVE {archive_name}: json={len(json_files)} accepted={accepted}")
        time.sleep(1.0)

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

    output_path = Path(args.output)
    report_path = Path(args.report)
    expected_scope = hashlib.sha256(SCOPE_PATH.read_bytes()).hexdigest()
    if output_path.is_file() and report_path.is_file():
        try:
            cached_report = json.loads(report_path.read_text(encoding="utf-8"))
            cached_matches = json.loads(output_path.read_text(encoding="utf-8"))
            if (cached_report.get("scope_sha256") == expected_scope
                    and cached_report.get("total_matches", 0) == len(cached_matches)
                    and len(cached_matches) > 0):
                print("CRICSHEET_DATASET_CACHE_HIT matches=" + str(len(cached_matches)))
                print("CRICSHEET_OUTPUT=" + str(output_path))
                return
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            pass

    matches, report = collect_matches()
    if not matches:
        raise SystemExit("No in-scope Cricsheet matches were accepted.")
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
