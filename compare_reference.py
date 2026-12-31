#!/usr/bin/env python3
"""Compare Crane flow-extractor output with the pandas reference.

Usage:
    python3 compare_reference.py --ours-dir out --reference-dir <final/processed_data> --stem Zepeto_7

The raw output `end_time` is deliberately the exact last-seen timestamp rather
than pandas' float-epoch nanosecond jitter, so `end_time` differences are
reported separately and are allowed unless --strict is given.
"""

from __future__ import annotations

import argparse
import collections
import csv
import sys
from pathlib import Path

RAW_STRING_COLS = set(
    "key proto_family start_time end_time termination_reason initiator_ip "
    "responder_ip quic_cid stun_seen tcp_syn_seen tcp_fin_rst_seen "
    "tcp_flags_seen last_seen raknet raknet_phase raknet_established "
    "raknet_close_seen raknet_msgs raknet_unknown_ids app_label activity "
    "category_label source_file".split()
)
RAW_INT_COLS = set(
    "flow_id gen initiator_port responder_port packets_fwd bytes_fwd "
    "packets_rev bytes_rev total_packets total_bytes "
    "raknet_fragments_seen".split()
)

AGG_STRING_COLS = set(
    "app_label activity source_file proto_family initiator_ip responder_ip "
    "termination_reason tcp_syn_seen tcp_fin_rst_seen stun_seen "
    "is_single_pkt raknet raknet_established raknet_close_seen "
    "tcp_flags_seen raknet_msgs raknet_unknown_ids category_label".split()
)
AGG_INT_COLS = set(
    "flow_id initiator_port responder_port total_packets total_bytes "
    "packets_fwd packets_rev bytes_fwd bytes_rev gen raknet_fragments_seen "
    "start_time end_time last_seen".split()
)

EXPECTED_END_TIME_ONLY = "end_time"


def load(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
        return list(reader.fieldnames or []), rows


def compare_table(
    label: str,
    ours_path: Path,
    reference_path: Path,
    string_cols: set[str],
    int_cols: set[str],
    strict: bool,
    strict_order: bool,
) -> list[str]:
    problems: list[str] = []
    if not ours_path.exists():
        return [f"{label}: missing output {ours_path}"]
    if not reference_path.exists():
        return [f"{label}: missing reference {reference_path}"]

    ours_header, ours_rows = load(ours_path)
    reference_header, reference_rows = load(reference_path)
    if ours_header != reference_header:
        problems.append(f"{label}: headers differ")
        only_ours = sorted(set(ours_header) - set(reference_header))
        only_ref = sorted(set(reference_header) - set(ours_header))
        if only_ours:
            problems.append(f"{label}: columns only in ours: {only_ours[:10]}")
        if only_ref:
            problems.append(f"{label}: columns only in reference: {only_ref[:10]}")
        return problems

    if len(ours_rows) != len(reference_rows):
        problems.append(
            f"{label}: rows differ ({len(ours_rows)} vs {len(reference_rows)})"
        )
    ours_by_id = {row["flow_id"]: row for row in ours_rows}
    reference_by_id = {row["flow_id"]: row for row in reference_rows}
    if set(ours_by_id) != set(reference_by_id):
        problems.append(f"{label}: flow_id sets differ")
    order_differences = sum(
        ours != reference
        for ours, reference in zip(
            [row["flow_id"] for row in ours_rows],
            [row["flow_id"] for row in reference_rows],
        )
    )
    if order_differences:
        if strict_order:
            problems.append(
                f"{label}: row (close) order differs in "
                f"{order_differences} positions"
            )
        else:
            print(
                f"{label}: note: row (close) order differs in "
                f"{order_differences} positions; values are compared by flow_id"
            )

    mismatches = collections.defaultdict(list)
    allowed = collections.defaultdict(list)
    for column in ours_header:
        for flow_id in sorted(ours_by_id, key=lambda value: int(value)):
            if flow_id not in reference_by_id:
                continue
            ours = ours_by_id[flow_id][column]
            reference = reference_by_id[flow_id][column]
            if ours == reference:
                continue
            if column in string_cols or column in int_cols:
                equal = False
            else:
                try:
                    equal = float(ours) == float(reference)
                except ValueError:
                    equal = False
            if equal:
                continue
            target = allowed if column == EXPECTED_END_TIME_ONLY else mismatches
            target[column].append((flow_id, ours, reference))

    if mismatches:
        problems.append(f"{label}: {len(mismatches)} unexpected differing columns")
        for column, items in sorted(
            mismatches.items(), key=lambda entry: -len(entry[1])
        )[:20]:
            problems.append(
                f"  {column}: {len(items)} rows, e.g. {items[0]}"
            )
    if allowed and strict:
        problems.append(f"{label}: end_time differs in {len(allowed['end_time'])} rows")

    print(
        f"{label}: {len(ours_rows)} rows, {len(ours_header)} columns; "
        f"{sum(len(items) for items in mismatches.values())} unexpected cell "
        f"differences; {sum(len(items) for items in allowed.values())} "
        "end_time differences"
    )
    return problems


def raw_invariants(rows: list[dict[str, str]]) -> dict[str, object]:
    return {
        "flows": len(rows),
        "packets": sum(int(float(row["total_packets"])) for row in rows),
        "bytes": sum(int(float(row["total_bytes"])) for row in rows),
        "protocols": collections.Counter(row["proto_family"] for row in rows),
        "terminations": collections.Counter(
            row["termination_reason"] for row in rows
        ),
        "labels": collections.Counter(row["app_label"] for row in rows),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ours-dir", type=Path, required=True)
    parser.add_argument("--reference-dir", type=Path, required=True)
    parser.add_argument("--stem", required=True)
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Fail when end_time differs from the pandas reference",
    )
    parser.add_argument(
        "--strict-order",
        action="store_true",
        help="Fail when row (close) order differs from the reference",
    )
    args = parser.parse_args()

    stems = {
        "raw": (f"{args.stem}.flows.csv", RAW_STRING_COLS, RAW_INT_COLS),
        "agg": (f"{args.stem}.flows_agg.csv", AGG_STRING_COLS, AGG_INT_COLS),
    }
    problems: list[str] = []
    for label, (name, string_cols, int_cols) in stems.items():
        problems.extend(
            compare_table(
                label,
                args.ours_dir / name,
                args.reference_dir / name,
                string_cols,
                int_cols,
                args.strict,
                args.strict_order,
            )
        )

    raw_name = f"{args.stem}.flows.csv"
    if (args.ours_dir / raw_name).exists() and (args.reference_dir / raw_name).exists():
        ours_invariants = raw_invariants(load(args.ours_dir / raw_name)[1])
        reference_invariants = raw_invariants(load(args.reference_dir / raw_name)[1])
        for key in ours_invariants:
            if ours_invariants[key] != reference_invariants[key]:
                problems.append(f"invariants differ for {key}")
        print("ours invariants:", ours_invariants)
        print("reference invariants:", reference_invariants)

    if problems:
        print("\nPROBLEMS:")
        for problem in problems:
            print(" -", problem)
        return 1
    print("\nAll compared cells match except the reported end_time differences.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
