"""Train only the isolated The Hundred checkpoint component.

This entry point deliberately filters mixed checkpoint datasets down to
THE_HUNDRED before any model fitting. It writes a separate candidate artifact
and never reads, overwrites, or retrains production model artifacts.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

try:
    from scripts.train_checkpoint_scenarios import select_training_format, train_and_evaluate
except ModuleNotFoundError as exc:
    if exc.name != "scripts":
        raise
    from train_checkpoint_scenarios import select_training_format, train_and_evaluate


def validate_hundred_states(states):
    if not isinstance(states, list) or not states:
        raise RuntimeError("Input must be a non-empty JSON list of checkpoint states.")

    hundred = select_training_format(states, "THE_HUNDRED")
    genders = {str(row.get("gender", "")).lower() for row in hundred}
    if not genders.issubset({"male", "female"}) or not genders:
        raise RuntimeError(f"Unexpected The Hundred gender values: {sorted(genders)}")

    checkpoints = {int(row.get("checkpoint", -1)) for row in hundred}
    if not checkpoints.issubset({5, 10, 15, 20}) or not checkpoints:
        raise RuntimeError(f"Invalid The Hundred checkpoint units: {sorted(checkpoints)}")

    required = {
        "date", "match_id", "batting_team_won", "final_innings_runs",
        "final_innings_wickets", "runs", "wickets",
        "runs_to_next_checkpoint", "wickets_to_next_checkpoint",
    }
    missing = sorted(required - set(hundred[0]))
    if missing:
        raise RuntimeError(f"The Hundred states are missing required fields: {missing}")

    return hundred


def main():
    parser = argparse.ArgumentParser(
        description="Train the Hundred-only checkpoint component; other formats are excluded."
    )
    parser.add_argument("--input", default="/content/checkpoint_states_with_hundred_candidate.json")
    parser.add_argument("--model", default="/content/the_hundred_checkpoint_candidate.joblib")
    parser.add_argument("--report", default="/content/the_hundred_checkpoint_report.json")
    parser.add_argument("--minimum-split-states", type=int, default=50)
    args = parser.parse_args()

    model_path = Path(args.model)
    report_path = Path(args.report)
    if model_path.exists() or report_path.exists():
        raise RuntimeError(
            "Refusing to overwrite an existing candidate model or report. "
            "Choose new output paths after inspecting the existing files."
        )

    states = json.loads(Path(args.input).read_text(encoding="utf-8"))
    hundred = validate_hundred_states(states)
    formats_in_input = Counter(str(row.get("format")) for row in states)

    print("INPUT STATES:", len(states))
    print("INPUT FORMATS:", dict(formats_in_input))
    print("SELECTED THE_HUNDRED STATES:", len(hundred))
    print("SELECTED GENDERS:", dict(Counter(str(row["gender"]).lower() for row in hundred)))
    print("SELECTED CHECKPOINT UNITS:", dict(Counter(int(row["checkpoint"]) for row in hundred)))
    print("OTHER FORMATS ENTERING TRAINING: 0")
    print("PRODUCTION MODEL FILES: NOT READ OR MODIFIED")
    print("STARTING THE HUNDRED-ONLY CANDIDATE TRAINING...")

    report = train_and_evaluate(
        hundred,
        str(model_path),
        str(report_path),
        required_format="THE_HUNDRED",
        minimum_split_states=args.minimum_split_states,
    )

    if report.get("training_format") != "THE_HUNDRED":
        raise RuntimeError("Training report format isolation check failed.")

    print("CHRONOLOGICAL SPLIT:", json.dumps(report["chronological_split"], sort_keys=True))
    print("ELO TEST:", json.dumps(report["elo_rating_test"], sort_keys=True))
    print("STATE-ONLY TEST:", json.dumps(report["state_only_baseline_test"], sort_keys=True))
    print("HUNDRED MODEL TEST:", json.dumps(report["team_context_test"], sort_keys=True))
    print("FUTURE RUNS MAE:", report["future_runs_mae"])
    print("FUTURE WICKETS MAE:", report["future_wickets_mae"])
    print("NEXT CHECKPOINT RUNS MAE:", report["next_checkpoint_runs_mae"])
    print("NEXT CHECKPOINT WICKETS MAE:", report["next_checkpoint_wickets_mae"])
    print("MODEL:", model_path)
    print("REPORT:", report_path)
    print("PRODUCTION READY:", report["production_ready"])
    print("OLD MODEL RETRAINED: NO")


if __name__ == "__main__":
    main()
