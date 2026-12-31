#!/usr/bin/env python3
"""Compare a prefix run against the full-reference flow tables.

A prefix run closes whatever is still active at the cut with `eof`; those
partial flows are excluded. Every other flow in the prefix completed inside
the prefix and must match the reference row with the same flow_id exactly
(except the deliberate `end_time` difference).

Usage:
    python3 compare_prefix_reference.py --ours-dir out_roblox \
        --reference-dir <final/processed_data> --stem Roblox_1
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

from compare_reference import (
    AGG_INT_COLS,
    AGG_STRING_COLS,
    RAW_INT_COLS,
    RAW_STRING_COLS,
)


def compare(
    label: str,
    ours_path: Path,
    reference_path: Path,
    string_cols: set[str],
    int_cols: set[str],
) -> list[str]:
    if not ours_path.exists():
        return [f"{label}: missing {ours_path}"]
    if not reference_path.exists():
        return [f"{label}: missing {reference_path}"]

    with ours_path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        header = list(reader.fieldnames or [])
        ours_rows = list(reader)
    selected = {
        row["flow_id"]: row
        for row in ours_rows
        if row["termination_reason"] != "eof"
    }

    mismatches: dict[str, int] = {}
    examples: dict[str, tuple[str, str, str]] = {}
    end_time_differences = 0
    found: set[str] = set()

    with reference_path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            flow_id = row["flow_id"]
            if flow_id not in selected:
                continue
            found.add(flow_id)
            ours = selected[flow_id]
            for column in header:
                left = ours[column]
                right = row[column]
                if left == right:
                    continue
                if column in string_cols or column in int_cols:
                    equal = False
                else:
                    try:
                        equal = float(left) == float(right)
                    except ValueError:
                        equal = False
                if equal:
                    continue
                if column == "end_time":
                    end_time_differences += 1
                    continue
                mismatches[column] = mismatches.get(column, 0) + 1
                examples.setdefault(column, (flow_id, left, right))

    missing = len(set(selected) - found)
    print(
        f"{label}: {len(selected)} non-eof flows; {len(header)} columns; "
        f"{sum(mismatches.values())} unexpected cell differences; "
        f"{end_time_differences} end_time differences; {missing} missing ids"
    )
    problems: list[str] = []
    if missing:
        problems.append(f"{label}: {missing} selected flow_ids absent from reference")
    if mismatches:
        problems.append(
            f"{label}: unexpected differences in {len(mismatches)} columns"
        )
        for column, count in sorted(
            mismatches.items(), key=lambda item: -item[1]
        )[:20]:
            problems.append(
                f"  {column}: {count}, e.g. {examples[column]}"
            )
    return problems


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ours-dir", type=Path, required=True)
    parser.add_argument("--reference-dir", type=Path, required=True)
    parser.add_argument("--stem", required=True)
    args = parser.parse_args()

    tables = [
        (
            "raw",
            args.ours_dir / f"{args.stem}.flows.csv",
            args.reference_dir / f"{args.stem}.flows.csv",
            RAW_STRING_COLS,
            RAW_INT_COLS,
        ),
        (
            "agg",
            args.ours_dir / f"{args.stem}.flows_agg.csv",
            args.reference_dir / f"{args.stem}.flows_agg.csv",
            AGG_STRING_COLS,
            AGG_INT_COLS,
        ),
    ]
    problems: list[str] = []
    for label, ours, reference, string_cols, int_cols in tables:
        problems.extend(
            compare(label, ours, reference, string_cols, int_cols)
        )
    if problems:
        print("\nPROBLEMS:")
        for problem in problems:
            print(" -", problem)
        return 1
    print("\nAll non-eof prefix flows match except end_time.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
