"""
show_ratings_table.py — Phase 1 ratings heatmap (Rhythm alone / 12/8 / 3/4 × R1..R12)

Usage (from the rhythm_study project root):
    python tools/show_ratings_table.py                  # all participants, averaged
    python tools/show_ratings_table.py <participant>    # one participant; LIKE match on session_id

Reads rhythm_study.db → phase1_ratings. Does not modify the database.
Outputs go under tables/<session_id>/ or tables/all_participants/.
"""

from __future__ import annotations

import csv
import re
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = PROJECT_ROOT / "rhythm_study.db"
TABLES_ROOT = PROJECT_ROOT / "tables"

# Same idea as extract_rhythm_id() in main.py: pull R1..R12 from the audio filename.
RHYTHM_RE = re.compile(r"R(\d+)", re.IGNORECASE)

# Known block_key values written by main.py build_study_flow / append_demo_response_row.
CONDITION_ORDER = ("Rhythm alone", "12/8 beat", "3/4 beat")
BLOCK_KEY_TO_CONDITION = {
    "rhythm_alone": "Rhythm alone",
    "twelve_eight": "12/8 beat",
    "three_four": "3/4 beat",
}
RHYTHM_COLS = [f"R{i}" for i in range(1, 13)]


def extract_rhythm_id(audio_file: str | None) -> str | None:
    """Pull R1, R12, etc. from audio_file the same way main.py does."""
    if not audio_file:
        return None
    # Prefer stem (matches main.py extract_rhythm_id on a Path).
    match = RHYTHM_RE.search(Path(audio_file).stem)
    if not match:
        match = RHYTHM_RE.search(audio_file)
    if not match:
        return None
    return f"R{match.group(1)}"


def condition_from_row(
    block_key: str | None, block_name: str | None, audio_file: str | None
) -> str | None:
    """
    Map a DB row to one of the three display conditions.

    Prefer block_key (set explicitly by main.py). Fall back to clear block_name /
    audio_file cues only when unambiguous. Return None if we cannot tell.
    """
    key = (block_key or "").strip()
    if key in BLOCK_KEY_TO_CONDITION:
        return BLOCK_KEY_TO_CONDITION[key]

    name = (block_name or "").lower()
    if "rhythm alone" in name:
        return "Rhythm alone"
    if "12/8" in name or "12-8" in name:
        return "12/8 beat"
    if "3/4" in name or "3-4" in name:
        return "3/4 beat"

    af = (audio_file or "").lower()
    if "rhythm alone" in af:
        return "Rhythm alone"
    if "12-8" in af or "12/8" in af:
        return "12/8 beat"
    if "3-4" in af or "3/4" in af:
        return "3/4 beat"

    return None


def main() -> None:
    participant_arg = sys.argv[1].strip() if len(sys.argv) > 1 else None

    if not DB_PATH.exists():
        print(f"Database not found: {DB_PATH}")
        print("Run build_database.py first after collecting Phase 1 ratings.")
        return

    # Step 1: connect to rhythm_study.db and read phase1_ratings.
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    all_rows = list(conn.execute("SELECT * FROM phase1_ratings"))
    conn.close()

    print(f"Loaded {len(all_rows)} row(s) from phase1_ratings in {DB_PATH.name}\n")

    # Step 2: FIRST print distinct block_key / block_name and 5 sample rows (no guessing).
    distinct = sorted(
        {(r["block_key"], r["block_name"]) for r in all_rows},
        key=lambda t: (str(t[0] or ""), str(t[1] or "")),
    )
    print("Distinct (block_key, block_name):")
    if not distinct:
        print("  (none — table is empty)")
    else:
        for bk, bn in distinct:
            print(f"  block_key={bk!r}  block_name={bn!r}")

    print("\n5 sample rows:")
    if not all_rows:
        print("  (none)")
    else:
        for r in all_rows[:5]:
            print(
                f"  session={r['session_id']!r} block_key={r['block_key']!r} "
                f"block_name={r['block_name']!r} audio_file={r['audio_file']!r} "
                f"rating={r['rating_1_to_5']!r}"
            )

    print("\nCondition mapping notes:")
    print("  From main.py, Phase 1 writes these block_key values:")
    print("    rhythm_alone  → Rhythm alone")
    print("    twelve_eight  → 12/8 beat")
    print("    three_four    → 3/4 beat")
    unknown = sorted(
        {
            (r["block_key"], r["block_name"], r["audio_file"])
            for r in all_rows
            if condition_from_row(r["block_key"], r["block_name"], r["audio_file"]) is None
        }
    )
    if unknown:
        print("  Rows we could NOT map from block_key/block_name — audio_file values:")
        for bk, bn, af in unknown[:20]:
            print(f"    block_key={bk!r} block_name={bn!r} audio_file={af!r}")
    elif all_rows:
        print("  All current rows map via block_key / block_name / audio_file.")
    else:
        print("  No rows yet. Collect Phase 1 ratings, run build_database.py, then re-run.")

    # Step 3: optional participant filter (LIKE on session_id); stop if ambiguous.
    rows = all_rows
    out_folder_name = "all_participants"
    if participant_arg:
        pattern = f"%{participant_arg}%"
        # Filter in Python so we can list exact session_id matches cleanly.
        matched_sessions = sorted(
            {
                r["session_id"]
                for r in all_rows
                if r["session_id"] and participant_arg.lower() in str(r["session_id"]).lower()
            }
        )
        # Also support SQL-style: substring already covers LIKE '%arg%' for typical labels.
        if not matched_sessions:
            print(f"\nNo session_id matched LIKE '%{participant_arg}%'.")
            print("Available session_id values:")
            sessions = sorted({r["session_id"] for r in all_rows if r["session_id"]})
            if not sessions:
                print("  (none)")
            else:
                for s in sessions:
                    print(f"  - {s}")
            return
        if len(matched_sessions) > 1:
            print(f"\nParticipant {participant_arg!r} matched more than one session_id:")
            for s in matched_sessions:
                print(f"  - {s}")
            print("Narrow the argument and try again.")
            return
        session_id = matched_sessions[0]
        rows = [r for r in all_rows if r["session_id"] == session_id]
        out_folder_name = str(session_id)
        print(f"\nFiltered to session_id={session_id!r} ({len(rows)} row(s)).")
    else:
        print(f"\nAll-participants mode ({len(rows)} row(s)).")

    # Step 4–5: extract rhythm id; group by condition × rhythm; average rating_1_to_5.
    sums: dict[tuple[str, str], float] = defaultdict(float)
    counts: dict[tuple[str, str], int] = defaultdict(int)
    skipped = 0

    for r in rows:
        condition = condition_from_row(r["block_key"], r["block_name"], r["audio_file"])
        rhythm = extract_rhythm_id(r["audio_file"])
        rating = r["rating_1_to_5"]
        if condition is None or rhythm is None or rating is None:
            skipped += 1
            continue
        try:
            rating_f = float(rating)
        except (TypeError, ValueError):
            skipped += 1
            continue
        key = (condition, rhythm)
        sums[key] += rating_f
        counts[key] += 1

    averages: dict[tuple[str, str], float] = {
        k: sums[k] / counts[k] for k in counts
    }
    print(f"Averaged cells: {len(averages)}  (skipped rows: {skipped})")

    # Step 6: build table — columns R1..R12, rows Rhythm alone / 12/8 beat / 3/4 beat.
    table_strs: list[list[str]] = []
    table_nums: list[list[float | None]] = []
    for condition in CONDITION_ORDER:
        row_nums: list[float | None] = []
        row_strs: list[str] = []
        for rid in RHYTHM_COLS:
            val = averages.get((condition, rid))
            row_nums.append(val)
            # Single participant: show as number; multi: average with 2 decimals.
            if val is None:
                row_strs.append("")
            elif participant_arg and counts.get((condition, rid), 0) == 1:
                # Their rating (may still be .0 if stored as float).
                row_strs.append(f"{val:g}")
            else:
                row_strs.append(f"{val:.2f}")
        table_nums.append(row_nums)
        table_strs.append(row_strs)

    print("\nAverage ratings (terminal):")
    header = f"{'Condition':<14}" + "".join(f"{c:>7}" for c in RHYTHM_COLS)
    print(header)
    print("-" * len(header))
    for condition, row_strs in zip(CONDITION_ORDER, table_strs):
        print(f"{condition:<14}" + "".join(f"{c:>7}" for c in row_strs))

    # Step 7: save timestamped CSV + PNG under tables/<session_id>/ (or all_participants/).
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    out_dir = TABLES_ROOT / out_folder_name
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / f"ratings_table_{stamp}.csv"
    png_path = out_dir / f"ratings_table_{stamp}.png"

    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["condition", *RHYTHM_COLS])
        for condition, row_strs in zip(CONDITION_ORDER, table_strs):
            writer.writerow([condition, *row_strs])

    # Step 8: draw PNG (1–5 color scale), show on screen, print save locations.
    try:
        import matplotlib.pyplot as plt
        from matplotlib import colors
    except ModuleNotFoundError:
        print(
            "\nmatplotlib is not installed.\n"
            "Install with:\n"
            "  ./.venv/bin/python -m pip install matplotlib\n"
            f"CSV was still saved to: {csv_path}"
        )
        return

    fig, ax = plt.subplots(figsize=(14, 3.2))
    ax.set_axis_off()

    cmap = plt.get_cmap("YlOrRd")
    norm = colors.Normalize(vmin=1.0, vmax=5.0)
    cell_colors: list[list[str]] = []
    for row_nums in table_nums:
        color_row: list[str] = []
        for val in row_nums:
            if val is None:
                color_row.append("#f3f4f6")
            else:
                color_row.append(colors.to_hex(cmap(norm(val))))
        cell_colors.append(color_row)

    title = (
        f"Phase 1 ratings — {out_folder_name}"
        if participant_arg
        else "Phase 1 average ratings — all participants"
    )
    the_table = ax.table(
        cellText=table_strs,
        rowLabels=list(CONDITION_ORDER),
        colLabels=RHYTHM_COLS,
        cellColours=cell_colors,
        loc="center",
        cellLoc="center",
    )
    the_table.auto_set_font_size(False)
    the_table.set_fontsize(11)
    the_table.scale(1.15, 2.0)
    ax.set_title(title, pad=12)
    fig.tight_layout()
    fig.savefig(png_path, dpi=150, bbox_inches="tight")

    print(f"\nSaved CSV: {csv_path}")
    print(f"Saved PNG: {png_path}")
    plt.show()


if __name__ == "__main__":
    main()
