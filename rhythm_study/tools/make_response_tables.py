"""
make_response_tables.py — Demo snapshot + cohort CSVs for spreadsheet viewing.

Generates under demos/response_tables/demo/:
  - part1_phase1.csv / part1_phase2.csv / part1_phase3.csv  (single-participant)
  - cohort/*.csv                                           (Part 1–25)

Usage (from project root):
    python tools/make_response_tables.py

Does not touch main.py or data/responses_demo.csv.
These files are FAKE demo numbers — safe to delete the whole demos/ folder later.
"""

from __future__ import annotations

import csv
import random
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEMO_DIR = PROJECT_ROOT / "demos" / "response_tables" / "demo"
COHORT_DIR = DEMO_DIR / "cohort"

RHYTHMS = [f"R{i}" for i in range(1, 13)]
N_PARTICIPANTS = 25

# Phase 1 "rhythm alone": only these 7 get scores; others stay blank.
PHASE1_RHYTHM_ALONE = frozenset({"R1", "R3", "R5", "R6", "R8", "R10", "R12"})

# Seeds keep demo numbers stable across re-runs.
PART1_SEED = 42
COHORT_SEED = 1001


def participant_label(n: int) -> str:
    return f"Part {n}"


def score(rng: random.Random) -> int:
    return rng.randint(1, 5)


def row_scores(
    rng: random.Random,
    active: frozenset[str] | None = None,
) -> list[str]:
    """12 cells for R1–R12; blank if rhythm not in active (None = all filled)."""
    cells: list[str] = []
    for rid in RHYTHMS:
        if active is None or rid in active:
            cells.append(str(score(rng)))
        else:
            cells.append("")
    return cells


def write_csv(path: Path, rows: list[list[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(rows)
    print(f"  wrote {path}")


def read_condition_row(path: Path, condition: str) -> list[str]:
    """Return the 12 score cells for a named condition row from a Part 1 CSV."""
    with path.open(newline="", encoding="utf-8") as f:
        for row in csv.reader(f):
            if row and row[0] == condition:
                cells = row[1:13]
                if len(cells) != 12:
                    raise ValueError(f"{path}: row '{condition}' expected 12 scores, got {len(cells)}")
                return cells
    raise KeyError(f"{path}: no row named {condition!r}")


def make_part1_phase1(rng: random.Random) -> list[list[str]]:
    return [
        [participant_label(1), *RHYTHMS],
        ["rhythm alone", *row_scores(rng, PHASE1_RHYTHM_ALONE)],
        ["12/8", *row_scores(rng, None)],
        ["3/4", *row_scores(rng, None)],
    ]


def make_part1_phase2_or_3(rng: random.Random) -> list[list[str]]:
    return [
        [participant_label(1), *RHYTHMS],
        ["12/8", *row_scores(rng, None)],
        ["3/4", *row_scores(rng, None)],
    ]


def make_cohort_table(
    *,
    title: str,
    part1_scores: list[str],
    active: frozenset[str] | None,
    rng: random.Random,
) -> list[list[str]]:
    rows: list[list[str]] = [[title, *RHYTHMS]]
    for n in range(1, N_PARTICIPANTS + 1):
        if n == 1:
            scores = list(part1_scores)
        else:
            scores = row_scores(rng, active)
        rows.append([participant_label(n), *scores])
    return rows


def main() -> None:
    print(f"Generating demo tables → {DEMO_DIR.resolve()}")

    # --- Part 1 snapshots (same shapes / seed as before) ---
    part1_rng = random.Random(PART1_SEED)
    p1_path = DEMO_DIR / "part1_phase1.csv"
    p2_path = DEMO_DIR / "part1_phase2.csv"
    p3_path = DEMO_DIR / "part1_phase3.csv"
    write_csv(p1_path, make_part1_phase1(part1_rng))
    write_csv(p2_path, make_part1_phase2_or_3(part1_rng))
    write_csv(p3_path, make_part1_phase2_or_3(part1_rng))

    # Part 1 cohort rows are read back from those files so they cannot drift.
    p1_alone = read_condition_row(p1_path, "rhythm alone")
    p1_128 = read_condition_row(p1_path, "12/8")
    p1_34 = read_condition_row(p1_path, "3/4")
    p2_128 = read_condition_row(p2_path, "12/8")
    p2_34 = read_condition_row(p2_path, "3/4")
    p3_128 = read_condition_row(p3_path, "12/8")
    p3_34 = read_condition_row(p3_path, "3/4")

    cohort_rng = random.Random(COHORT_SEED)
    print(f"Generating cohort tables → {COHORT_DIR.resolve()}")

    cohort_specs = [
        (
            "cohort_phase1_rhythm_alone.csv",
            "Phase 1 rhythm alone",
            p1_alone,
            PHASE1_RHYTHM_ALONE,
        ),
        ("cohort_phase1_12-8.csv", "Phase 1 12/8", p1_128, None),
        ("cohort_phase1_3-4.csv", "Phase 1 3/4", p1_34, None),
        (
            "cohort_phase2_12-8_day1.csv",
            "Phase 2 12/8 (Day 1)",
            p2_128,
            None,
        ),
        (
            "cohort_phase2_3-4_day2.csv",
            "Phase 2 3/4 (Day 2)",
            p2_34,
            None,
        ),
        (
            "cohort_phase3_12-8_day1.csv",
            "Phase 3 12/8 (Day 1)",
            p3_128,
            None,
        ),
        (
            "cohort_phase3_3-4_day2.csv",
            "Phase 3 3/4 (Day 2)",
            p3_34,
            None,
        ),
    ]

    for filename, title, part1_scores, active in cohort_specs:
        write_csv(
            COHORT_DIR / filename,
            make_cohort_table(
                title=title,
                part1_scores=part1_scores,
                active=active,
                rng=cohort_rng,
            ),
        )

    print("Done.")


if __name__ == "__main__":
    main()
