"""Prepare only The Hundred checkpoint states from Cricsheet's Hundred archive.

The builder is constrained to the selected Hundred match index and a dedicated
Hundred archive. No ODI, T20I, or T20-league match rows are written.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from zipfile import ZipFile

try:
    from scripts.download_cricsheet_training_data import fetch_archive, load_scope
    from scripts.cricsheet_features import extract_match_summary
    from scripts import checkpoint_scenario_data
except ModuleNotFoundError as exc:
    if exc.name != "scripts":
        raise
    from download_cricsheet_training_data import fetch_archive, load_scope
    from cricsheet_features import extract_match_summary
    import checkpoint_scenario_data


EXCLUDED_ANOMALOUS_MATCHES = {
    "1299160": "Raw source contains 101 legal balls in a 100-ball regulation innings."
}


def collect_hundred_matches():
    scope = load_scope()
    allowed_leagues = set(scope["existing_t20_leagues"])
    archive = fetch_archive("hnd_json.zip")
    matches = []
    excluded = []

    try:
        for name in sorted(
            member for member in archive.namelist()
            if member.lower().endswith(".json")
        ):
            match_id = Path(name).stem
            payload = json.loads(archive.read(name).decode("utf-8"))
            summary = extract_match_summary(
                payload,
                match_id=match_id,
                source_competition="The Hundred",
                allowed_leagues=allowed_leagues,
            )
            if summary is None or summary.get("format") != "THE_HUNDRED":
                continue
            if match_id in EXCLUDED_ANOMALOUS_MATCHES:
                excluded.append({
                    "match_id": match_id,
                    "date": summary.get("date"),
                    "teams": summary.get("teams"),
                    "gender": summary.get("gender"),
                    "reason": EXCLUDED_ANOMALOUS_MATCHES[match_id],
                })
                continue
            summary["data_source"] = "Cricsheet"
            summary["source_archive"] = "hnd_json.zip"
            matches.append(summary)
    finally:
        archive.close()

    if not matches:
        raise RuntimeError("No valid The Hundred matches were found in hnd_json.zip.")
    return matches, excluded


def build_hundred_states():
    matches, excluded = collect_hundred_matches()

    # The existing builder reads an archive internally. In this isolated process,
    # redirect that one read to hnd_json.zip; its match index contains Hundred only.
    original_fetch_archive = checkpoint_scenario_data.fetch_archive
    checkpoint_scenario_data.fetch_archive = lambda _archive_name: fetch_archive("hnd_json.zip")
    try:
        states, coverage = checkpoint_scenario_data.build_checkpoint_dataset(matches)
    finally:
        checkpoint_scenario_data.fetch_archive = original_fetch_archive

    formats = {str(row.get("format")) for row in states}
    if formats != {"THE_HUNDRED"}:
        raise RuntimeError(f"Format isolation failed while building states: {sorted(formats)}")

    checkpoints = Counter(int(row["checkpoint"]) for row in states)
    genders = Counter(str(row["gender"]).lower() for row in states)
    if not set(checkpoints).issubset({5, 10, 15, 20}):
        raise RuntimeError(f"Unexpected Hundred checkpoint units: {dict(checkpoints)}")
    if not set(genders).issubset({"male", "female"}):
        raise RuntimeError(f"Unexpected Hundred gender values: {dict(genders)}")

    coverage["source_archive"] = "hnd_json.zip"
    coverage["accepted_hundred_matches"] = len(matches)
    coverage["excluded_anomalous_matches"] = excluded
    coverage["checkpoint_units"] = dict(checkpoints)
    coverage["gender_states"] = dict(genders)
    coverage["archives"] = {
        "hnd_json.zip": {
            "label": "Cricsheet The Hundred JSON archive",
            "accepted_matches": len(matches),
        }
    }
    return states, coverage


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--states", default="/content/hundred_checkpoint_states.json")
    parser.add_argument("--coverage", default="/content/hundred_checkpoint_coverage.json")
    args = parser.parse_args()

    states_path = Path(args.states)
    coverage_path = Path(args.coverage)
    if states_path.exists() or coverage_path.exists():
        raise RuntimeError(
            "Refusing to overwrite existing Hundred data or coverage files. "
            "Inspect them or choose new output paths."
        )

    states, coverage = build_hundred_states()
    states_path.write_text(json.dumps(states, ensure_ascii=False), encoding="utf-8")
    coverage_path.write_text(json.dumps(coverage, ensure_ascii=False, indent=2), encoding="utf-8")

    print("SOURCE ARCHIVE: hnd_json.zip")
    print("THE HUNDRED MATCHES:", coverage["accepted_hundred_matches"])
    print("THE HUNDRED CHECKPOINT STATES:", len(states))
    print("GENDER STATES:", json.dumps(coverage["gender_states"], sort_keys=True))
    print("CHECKPOINT UNITS:", json.dumps(coverage["checkpoint_units"], sort_keys=True))
    print("EXCLUDED ANOMALOUS MATCHES:", json.dumps(coverage["excluded_anomalous_matches"]))
    print("OTHER FORMATS IN OUTPUT: 0")
    print("STATES:", states_path)
    print("COVERAGE:", coverage_path)
    print("MODEL TRAINING: NOT STARTED")


if __name__ == "__main__":
    main()
