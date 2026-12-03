"""
make_stats_workbook.py — Statistics workbook for the DEMO response tables.

Reads the demo cohort CSVs (Part 1–25 x R1–R12) and builds one Excel workbook with
live formulas, summary stats, and native charts:

    demos/response_tables/demo/rhythm_stats_demo.xlsx

Usage (from project root):
    ./.venv/bin/python tools/make_stats_workbook.py

Does not modify the CSVs, main.py, responses_demo.csv, or demos/admin_ui/.
All numbers are RANDOM DEMO values — not real study results.
"""

from __future__ import annotations

import csv
from pathlib import Path

from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.formatting.rule import ColorScaleRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.hyperlink import Hyperlink

# ---------------------------------------------------------------------------
# Paths / constants
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEMO_DIR = PROJECT_ROOT / "demos" / "response_tables" / "demo"
COHORT_DIR = DEMO_DIR / "cohort"
OUT_PATH = DEMO_DIR / "rhythm_stats_demo.xlsx"

# Single-participant snapshots (only used to sanity-check Part 1 matches the cohort tables).
PART1_SNAPSHOTS = {
    "phase1": DEMO_DIR / "part1_phase1.csv",
    "phase2": DEMO_DIR / "part1_phase2.csv",
    "phase3": DEMO_DIR / "part1_phase3.csv",
}

N_RHYTHMS = 12
N_PARTICIPANTS = 25
RHYTHMS = [f"R{i}" for i in range(1, N_RHYTHMS + 1)]

# (tab name, csv filename, human title, phase key, snapshot row label)
TABLES = [
    ("P1 Rhythm Alone", "cohort_phase1_rhythm_alone.csv", "Phase 1 rhythm alone", "phase1", "rhythm alone"),
    ("P1 12-8", "cohort_phase1_12-8.csv", "Phase 1 12/8", "phase1", "12/8"),
    ("P1 3-4", "cohort_phase1_3-4.csv", "Phase 1 3/4", "phase1", "3/4"),
    ("P2 12-8 D1", "cohort_phase2_12-8_day1.csv", "Phase 2 12/8 (Day 1)", "phase2", "12/8"),
    ("P2 3-4 D2", "cohort_phase2_3-4_day2.csv", "Phase 2 3/4 (Day 2)", "phase2", "3/4"),
    ("P3 12-8 D1", "cohort_phase3_12-8_day1.csv", "Phase 3 12/8 (Day 1)", "phase3", "12/8"),
    ("P3 3-4 D2", "cohort_phase3_3-4_day2.csv", "Phase 3 3/4 (Day 2)", "phase3", "3/4"),
]
TAB_NAMES = [t[0] for t in TABLES]
TAB_TITLES = {t[0]: t[2] for t in TABLES}

# Data-tab layout (identical for every data tab).
HEADER_ROW = 1
FIRST_DATA_ROW = 2
LAST_DATA_ROW = FIRST_DATA_ROW + N_PARTICIPANTS - 1  # 26
FIRST_COL = 2  # B = R1
LAST_COL = FIRST_COL + N_RHYTHMS - 1  # M = R12
MEAN_COL = LAST_COL + 1  # N
FOOTER_START = LAST_DATA_ROW + 2  # one blank row, then footers
FOOTERS = [
    # (label, formula template with {rng}, number format, min values needed)
    ("Count", "COUNT({rng})", "0", 0),
    ("Mean", "AVERAGE({rng})", "0.0", 1),
    ("Median", "MEDIAN({rng})", "0.0", 1),
    ("Min", "MIN({rng})", "0", 1),
    ("Max", "MAX({rng})", "0", 1),
    ("Std Dev", "_xlfn.STDEV.S({rng})", "0.0", 2),
]
FOOTER_ROW = {label: FOOTER_START + i for i, (label, *_rest) in enumerate(FOOTERS)}

# Styles
HEADER_FILL = PatternFill("solid", fgColor="DCE6EE")
FOOTER_FILL = PatternFill("solid", fgColor="F3F0EA")
DEMO_FILL = PatternFill("solid", fgColor="FDE2E0")
SECTION_FILL = PatternFill("solid", fgColor="E4F0EE")
BOLD = Font(bold=True)
TITLE_FONT = Font(bold=True, size=16)
DEMO_FONT = Font(bold=True, color="9B1C1C")
THIN = Side(style="thin", color="C9D2DA")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
CENTER = Alignment(horizontal="center", vertical="center")

DEMO_NOTE = "DEMO DATA — random values for layout testing only. Not real study results."


# ---------------------------------------------------------------------------
# Reading CSVs
# ---------------------------------------------------------------------------
def to_cell(raw: str) -> int | None:
    """Blank -> None (not run), otherwise int. Never turns blanks into 0."""
    raw = raw.strip()
    return int(raw) if raw else None


def read_cohort(path: Path) -> list[list[int | None]]:
    """Return 25 rows of 12 scores (None for blanks); validates the layout."""
    with path.open(newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    if len(rows) != N_PARTICIPANTS + 1:
        raise ValueError(f"{path}: expected {N_PARTICIPANTS + 1} rows, got {len(rows)}")
    if rows[0][1:] != RHYTHMS:
        raise ValueError(f"{path}: header is not R1..R12")
    scores: list[list[int | None]] = []
    for i, row in enumerate(rows[1:], start=1):
        if row[0] != f"Part {i}":
            raise ValueError(f"{path}: row {i} label is {row[0]!r}, expected 'Part {i}'")
        scores.append([to_cell(c) for c in row[1 : N_RHYTHMS + 1]])
    return scores


def read_snapshot_row(path: Path, label: str) -> list[int | None]:
    with path.open(newline="", encoding="utf-8") as f:
        for row in csv.reader(f):
            if row and row[0] == label:
                return [to_cell(c) for c in row[1 : N_RHYTHMS + 1]]
    raise KeyError(f"{path}: no row {label!r}")


# ---------------------------------------------------------------------------
# Formula helpers
# ---------------------------------------------------------------------------
def q(sheet: str) -> str:
    """Quote a sheet name for use in formulas."""
    return f"'{sheet}'"


def data_range(sheet: str) -> str:
    """Whole score block of a data tab, e.g. 'P2 12-8 D1'!$B$2:$M$26."""
    return f"{q(sheet)}!${get_column_letter(FIRST_COL)}${FIRST_DATA_ROW}:${get_column_letter(LAST_COL)}${LAST_DATA_ROW}"


# ---------------------------------------------------------------------------
# Sheet builders
# ---------------------------------------------------------------------------
def build_data_sheet(wb: Workbook, tab: str, title: str, scores: list[list[int | None]]) -> None:
    ws = wb.create_sheet(tab)

    # Header row.
    ws.cell(HEADER_ROW, 1, title)
    for i, rid in enumerate(RHYTHMS):
        ws.cell(HEADER_ROW, FIRST_COL + i, rid)
    ws.cell(HEADER_ROW, MEAN_COL, "Mean (participant)")
    for c in range(1, MEAN_COL + 1):
        cell = ws.cell(HEADER_ROW, c)
        cell.font = BOLD
        cell.fill = HEADER_FILL
        cell.border = BOX
        cell.alignment = CENTER if c > 1 else Alignment(vertical="center")

    # Participant rows (None stays an empty cell).
    first_l, last_l = get_column_letter(FIRST_COL), get_column_letter(LAST_COL)
    for p, row_scores in enumerate(scores, start=1):
        r = FIRST_DATA_ROW + p - 1
        ws.cell(r, 1, f"Part {p}").font = BOLD
        for i, value in enumerate(row_scores):
            cell = ws.cell(r, FIRST_COL + i, value)
            cell.alignment = CENTER
            cell.border = BOX
        rng = f"{first_l}{r}:{last_l}{r}"
        mean_cell = ws.cell(r, MEAN_COL, f'=IF(COUNT({rng})=0,"n/a",AVERAGE({rng}))')
        mean_cell.number_format = "0.0"
        mean_cell.alignment = CENTER
        mean_cell.border = BOX

    # Footer stats per rhythm column (live formulas; blanks ignored).
    for label, template, fmt, min_n in FOOTERS:
        r = FOOTER_ROW[label]
        label_cell = ws.cell(r, 1, label)
        label_cell.font = BOLD
        label_cell.fill = FOOTER_FILL
        label_cell.border = BOX
        for i in range(N_RHYTHMS):
            col = get_column_letter(FIRST_COL + i)
            rng = f"{col}${FIRST_DATA_ROW}:{col}${LAST_DATA_ROW}"
            core = template.format(rng=rng)
            if min_n == 0:
                formula = f"={core}"
            else:
                formula = f'=IF(COUNT({rng})<{min_n},"n/a",{core})'
            cell = ws.cell(r, FIRST_COL + i, formula)
            cell.number_format = fmt
            cell.alignment = CENTER
            cell.fill = FOOTER_FILL
            cell.border = BOX

    # Formatting.
    ws.freeze_panes = ws.cell(FIRST_DATA_ROW, FIRST_COL)  # B2: header row + participant column
    ws.column_dimensions["A"].width = 24
    for c in range(FIRST_COL, LAST_COL + 1):
        ws.column_dimensions[get_column_letter(c)].width = 7
    ws.column_dimensions[get_column_letter(MEAN_COL)].width = 19
    ws.row_dimensions[HEADER_ROW].height = 22

    # Heatmap-style color scale on the Phase 2 12/8 cohort tab (Chart 4).
    if tab == "P2 12-8 D1":
        ws.conditional_formatting.add(
            f"{first_l}{FIRST_DATA_ROW}:{last_l}{LAST_DATA_ROW}",
            ColorScaleRule(
                start_type="num", start_value=1, start_color="F8F4EC",
                mid_type="num", mid_value=3, mid_color="9CCBC4",
                end_type="num", end_value=5, end_color="1F524E",
            ),
        )


def build_stats_sheet(wb: Workbook) -> dict[str, int]:
    """Stats tab. Returns key row numbers used by charts."""
    ws = wb.create_sheet("Stats")
    ws["A1"] = "Stats"
    ws["A1"].font = TITLE_FONT
    ws["A2"] = DEMO_NOTE
    ws["A2"].font = DEMO_FONT
    for c in range(1, 10):
        ws.cell(2, c).fill = DEMO_FILL
    ws["A3"] = (
        "Phase 1 rhythm alone only runs R1, R3, R5, R6, R8, R10, R12 — "
        "the other 5 rhythms show n/a (not run, not zero)."
    )
    ws["A3"].font = Font(italic=True, color="4A5568")

    # --- Section 1: per-rhythm averages across all 25 participants ---
    sec1_title = 5
    ws.cell(sec1_title, 1, "1. Average score per rhythm (all 25 participants)").font = BOLD
    hdr = sec1_title + 1  # 6
    ws.cell(hdr, 1, "Rhythm")
    for j, tab in enumerate(TAB_NAMES):
        ws.cell(hdr, 2 + j, tab)
    for c in range(1, 2 + len(TAB_NAMES)):
        cell = ws.cell(hdr, c)
        cell.font = BOLD
        cell.fill = HEADER_FILL
        cell.border = BOX
        cell.alignment = CENTER

    mean_row_on_data = FOOTER_ROW["Mean"]
    first_rhythm_row = hdr + 1  # 7
    for i, rid in enumerate(RHYTHMS):
        r = first_rhythm_row + i
        ws.cell(r, 1, rid).font = BOLD
        ws.cell(r, 1).border = BOX
        src_col = get_column_letter(FIRST_COL + i)
        for j, tab in enumerate(TAB_NAMES):
            cell = ws.cell(r, 2 + j, f"={q(tab)}!{src_col}{mean_row_on_data}")
            cell.number_format = "0.0"
            cell.alignment = CENTER
            cell.border = BOX
    last_rhythm_row = first_rhythm_row + N_RHYTHMS - 1  # 18

    overall_row = last_rhythm_row + 1
    n_row = overall_row + 1
    ws.cell(overall_row, 1, "Overall mean").font = BOLD
    ws.cell(n_row, 1, "Scores counted (n)").font = BOLD
    for j, tab in enumerate(TAB_NAMES):
        rng = data_range(tab)
        c1 = ws.cell(overall_row, 2 + j, f'=IF(COUNT({rng})=0,"n/a",AVERAGE({rng}))')
        c1.number_format = "0.0"
        c2 = ws.cell(n_row, 2 + j, f"=COUNT({rng})")
        c2.number_format = "0"
        for c in (c1, c2):
            c.alignment = CENTER
            c.fill = FOOTER_FILL
            c.border = BOX
    for r in (overall_row, n_row):
        ws.cell(r, 1).fill = FOOTER_FILL
        ws.cell(r, 1).border = BOX

    # --- Section 2: comparisons ---
    sec2 = n_row + 3
    ws.cell(sec2, 1, "2. Comparisons (mean of all scores, blanks ignored)").font = BOLD

    # 2a: Phase 2 vs Phase 3 (both meters combined)
    a_hdr = sec2 + 1
    for c, text in enumerate(["Phase 2 vs Phase 3", "Mean", "n"], start=1):
        ws.cell(a_hdr, c, text)
    p2 = (data_range("P2 12-8 D1"), data_range("P2 3-4 D2"))
    p3 = (data_range("P3 12-8 D1"), data_range("P3 3-4 D2"))
    ws.cell(a_hdr + 1, 1, "Phase 2 (12/8 + 3/4)")
    ws.cell(a_hdr + 1, 2, f"=AVERAGE({p2[0]},{p2[1]})")
    ws.cell(a_hdr + 1, 3, f"=COUNT({p2[0]},{p2[1]})")
    ws.cell(a_hdr + 2, 1, "Phase 3 (12/8 + 3/4)")
    ws.cell(a_hdr + 2, 2, f"=AVERAGE({p3[0]},{p3[1]})")
    ws.cell(a_hdr + 2, 3, f"=COUNT({p3[0]},{p3[1]})")
    ws.cell(a_hdr + 3, 1, "Difference (Phase 3 − Phase 2)")
    ws.cell(a_hdr + 3, 2, f"=B{a_hdr + 2}-B{a_hdr + 1}")
    for r in range(a_hdr + 1, a_hdr + 4):
        ws.cell(r, 2).number_format = "0.00"
        ws.cell(r, 3).number_format = "0"
    _style_block(ws, a_hdr, a_hdr + 3, 3)

    # 2b: Day 1 (12/8) vs Day 2 (3/4), per phase and combined
    b_hdr = a_hdr + 6
    for c, text in enumerate(["Day 1 (12/8) vs Day 2 (3/4)", "Phase 2", "Phase 3", "Both phases"], start=1):
        ws.cell(b_hdr, c, text)
    d1_p2, d2_p2 = data_range("P2 12-8 D1"), data_range("P2 3-4 D2")
    d1_p3, d2_p3 = data_range("P3 12-8 D1"), data_range("P3 3-4 D2")
    ws.cell(b_hdr + 1, 1, "Day 1 — 12/8")
    ws.cell(b_hdr + 1, 2, f"=AVERAGE({d1_p2})")
    ws.cell(b_hdr + 1, 3, f"=AVERAGE({d1_p3})")
    ws.cell(b_hdr + 1, 4, f"=AVERAGE({d1_p2},{d1_p3})")
    ws.cell(b_hdr + 2, 1, "Day 2 — 3/4")
    ws.cell(b_hdr + 2, 2, f"=AVERAGE({d2_p2})")
    ws.cell(b_hdr + 2, 3, f"=AVERAGE({d2_p3})")
    ws.cell(b_hdr + 2, 4, f"=AVERAGE({d2_p2},{d2_p3})")
    ws.cell(b_hdr + 3, 1, "Difference (Day 2 − Day 1)")
    for c in (2, 3, 4):
        col = get_column_letter(c)
        ws.cell(b_hdr + 3, c, f"={col}{b_hdr + 2}-{col}{b_hdr + 1}")
    for r in range(b_hdr + 1, b_hdr + 4):
        for c in (2, 3, 4):
            ws.cell(r, c).number_format = "0.00"
    _style_block(ws, b_hdr, b_hdr + 3, 4)

    # --- Section 3: Phase 1 rating histogram ---
    sec3 = b_hdr + 6
    ws.cell(sec3, 1, "3. Phase 1 rating counts (rhythm alone + 12/8 + 3/4, blanks excluded)").font = BOLD
    h_hdr = sec3 + 1
    for c, text in enumerate(["Rating", "Count", "% of ratings"], start=1):
        ws.cell(h_hdr, c, text)
    p1_ranges = [data_range(t) for t in ("P1 Rhythm Alone", "P1 12-8", "P1 3-4")]
    first_hist = h_hdr + 1
    total_row = first_hist + 5
    for k in range(1, 6):
        r = first_hist + k - 1
        ws.cell(r, 1, k)
        ws.cell(r, 2, "=" + "+".join(f"COUNTIF({rng},{k})" for rng in p1_ranges)).number_format = "0"
        ws.cell(r, 3, f"=IF($B${total_row}=0,0,B{r}/$B${total_row})").number_format = "0.0%"
    ws.cell(total_row, 1, "Total")
    ws.cell(total_row, 2, f"=SUM(B{first_hist}:B{total_row - 1})").number_format = "0"
    ws.cell(total_row, 3, f"=SUM(C{first_hist}:C{total_row - 1})").number_format = "0.0%"
    _style_block(ws, h_hdr, total_row, 3)
    for r in range(first_hist, total_row + 1):
        ws.cell(r, 1).alignment = CENTER
    ws.cell(total_row, 1).font = BOLD

    # Formatting.
    ws.column_dimensions["A"].width = 34
    for c in range(2, 2 + len(TAB_NAMES)):
        ws.column_dimensions[get_column_letter(c)].width = 16
    ws.freeze_panes = "B4"

    return {
        "hdr": hdr,
        "first_rhythm_row": first_rhythm_row,
        "last_rhythm_row": last_rhythm_row,
        "h_hdr": h_hdr,
        "first_hist": first_hist,
        "last_hist": total_row - 1,
    }


def _style_block(ws, header_row: int, last_row: int, n_cols: int) -> None:
    """Header fill + borders for a small stats table."""
    for r in range(header_row, last_row + 1):
        for c in range(1, n_cols + 1):
            cell = ws.cell(r, c)
            cell.border = BOX
            if r == header_row:
                cell.font = BOLD
                cell.fill = HEADER_FILL
                cell.alignment = CENTER if c > 1 else Alignment(vertical="center")
            elif c > 1:
                cell.alignment = CENTER


def build_charts_sheet(wb: Workbook, stats_rows: dict[str, int]) -> None:
    ws = wb.create_sheet("Charts")
    stats = wb["Stats"]

    ws["A1"] = "Charts"
    ws["A1"].font = TITLE_FONT
    ws["A2"] = DEMO_NOTE
    ws["A2"].font = DEMO_FONT
    for c in range(1, 14):
        ws.cell(2, c).fill = DEMO_FILL

    # Participant picker for the line chart.
    ws["A4"] = "Participant (pick one):"
    ws["A4"].font = BOLD
    ws["B4"] = "Part 1"
    ws["B4"].fill = PatternFill("solid", fgColor="FFF4C2")
    ws["B4"].font = BOLD
    ws["B4"].border = BOX
    ws.merge_cells("B4:C4")
    dv = DataValidation(
        type="list",
        formula1=f'"{",".join(f"Part {i}" for i in range(1, N_PARTICIPANTS + 1))}"',
        allow_blank=False,
        showDropDown=False,
    )
    dv.error = "Pick Part 1 – Part 25 from the list."
    dv.errorTitle = "Unknown participant"
    ws.add_data_validation(dv)
    dv.add("B4")
    ws["D4"] = "← change this cell and the line chart updates"
    ws["D4"].font = Font(italic=True, color="4A5568")

    # Helper table feeding chart 3 (one row per table, R1..R12 across).
    helper_hdr = 6
    ws.cell(helper_hdr, 1, "Selected participant's scores")
    for i, rid in enumerate(RHYTHMS):
        ws.cell(helper_hdr, 2 + i, rid)
    for c in range(1, 2 + N_RHYTHMS):
        cell = ws.cell(helper_hdr, c)
        cell.font = BOLD
        cell.fill = HEADER_FILL
        cell.border = BOX
        cell.alignment = CENTER if c > 1 else Alignment(vertical="center")

    # Line chart skips rhythm alone (it has blanks); the other six tables are fully filled.
    line_tabs = [t for t in TAB_NAMES if t != "P1 Rhythm Alone"]
    for k, tab in enumerate(line_tabs):
        r = helper_hdr + 1 + k
        ws.cell(r, 1, TAB_TITLES[tab]).border = BOX
        for i in range(N_RHYTHMS):
            src_col = get_column_letter(FIRST_COL + i)
            col_rng = f"{q(tab)}!{src_col}${FIRST_DATA_ROW}:{src_col}${LAST_DATA_ROW}"
            names = f"{q(tab)}!$A${FIRST_DATA_ROW}:$A${LAST_DATA_ROW}"
            cell = ws.cell(r, 2 + i, f"=INDEX({col_rng},MATCH($B$4,{names},0))")
            cell.alignment = CENTER
            cell.border = BOX
    helper_last = helper_hdr + len(line_tabs)

    ws.column_dimensions["A"].width = 34
    for c in range(2, 2 + N_RHYTHMS):
        ws.column_dimensions[get_column_letter(c)].width = 7

    # ---- Chart 1: bar, average score per rhythm (Phase 2/3 tables) ----
    hdr = stats_rows["hdr"]
    r1, r2 = stats_rows["first_rhythm_row"], stats_rows["last_rhythm_row"]
    bar = BarChart()
    bar.type = "col"
    bar.grouping = "clustered"
    bar.title = "Average score per rhythm (Phase 2 & 3)"
    bar.y_axis.title = "Average score (1–5)"
    bar.x_axis.title = "Rhythm"
    bar.y_axis.scaling.min = 0
    bar.y_axis.scaling.max = 5
    p23_cols = [2 + TAB_NAMES.index(t) for t in ("P2 12-8 D1", "P2 3-4 D2", "P3 12-8 D1", "P3 3-4 D2")]
    for col in p23_cols:
        bar.add_data(Reference(stats, min_col=col, min_row=hdr, max_row=r2), titles_from_data=True)
    bar.set_categories(Reference(stats, min_col=1, min_row=r1, max_row=r2))
    bar.x_axis.delete = False
    bar.y_axis.delete = False
    bar.legend.position = "b"
    bar.width, bar.height = 19, 9.5

    # ---- Chart 2: Phase 1 histogram ----
    h1, h2 = stats_rows["first_hist"], stats_rows["last_hist"]
    hist = BarChart()
    hist.type = "col"
    hist.title = "Phase 1 rating distribution"
    hist.y_axis.title = "Number of ratings"
    hist.x_axis.title = "Rating (1 = simple, 5 = complex)"
    hist.add_data(Reference(stats, min_col=2, min_row=stats_rows["h_hdr"], max_row=h2), titles_from_data=True)
    hist.set_categories(Reference(stats, min_col=1, min_row=h1, max_row=h2))
    hist.x_axis.delete = False
    hist.y_axis.delete = False
    hist.legend = None
    hist.gapWidth = 40
    hist.width, hist.height = 19, 9.5

    # ---- Chart 3: line, one participant across R1..R12 ----
    line = LineChart()
    line.title = "Selected participant — scores by rhythm"
    line.y_axis.title = "Score (1–5)"
    line.x_axis.title = "Rhythm"
    line.y_axis.scaling.min = 0
    line.y_axis.scaling.max = 5
    for r in range(helper_hdr + 1, helper_last + 1):
        line.add_data(Reference(ws, min_col=1, max_col=1 + N_RHYTHMS, min_row=r, max_row=r), from_rows=True, titles_from_data=True)
    line.set_categories(Reference(ws, min_col=2, max_col=1 + N_RHYTHMS, min_row=helper_hdr, max_row=helper_hdr))
    line.x_axis.delete = False
    line.y_axis.delete = False
    line.legend.position = "b"
    line.width, line.height = 19, 9.5

    # Layout: 2 across. Chart 4 (heatmap) is color-scale formatting on the 'P2 12-8 D1' tab.
    top = helper_last + 3
    ws.cell(top - 1, 1, "Heatmap: open the 'P2 12-8 D1' tab — scores are color-scaled (1 = pale, 5 = dark).").font = Font(
        italic=True, color="4A5568"
    )
    ws.add_chart(bar, f"A{top}")
    ws.add_chart(hist, f"L{top}")
    ws.add_chart(line, f"A{top + 21}")


def build_summary_sheet(wb: Workbook) -> None:
    ws = wb.active
    ws.title = "Summary"
    ws["A1"] = "Rhythm Study · Stats workbook"
    ws["A1"].font = Font(bold=True, size=20)
    ws["A2"] = DEMO_NOTE
    ws["A2"].font = DEMO_FONT
    for c in range(1, 4):
        ws.cell(2, c).fill = DEMO_FILL

    lines = [
        "How to read this:",
        "• Each data tab is one cohort table: Part 1–25 down the side, rhythms R1–R12 across the top (scores 1–5).",
        "• Blank cells mean the rhythm was not run. Blanks are ignored in every average — never counted as 0.",
        "• Footer rows and the Stats tab are live formulas: edit a score and the numbers and charts update.",
    ]
    for i, text in enumerate(lines):
        cell = ws.cell(4 + i, 1, text)
        if i == 0:
            cell.font = BOLD

    r = 4 + len(lines) + 1
    ws.cell(r, 1, "Tabs").font = BOLD
    ws.cell(r, 2, "What it shows").font = BOLD
    for c in (1, 2):
        ws.cell(r, c).fill = HEADER_FILL
        ws.cell(r, c).border = BOX

    entries = [
        ("Stats", "Per-rhythm averages, Phase 2 vs 3 and Day 1 vs Day 2 comparisons, Phase 1 rating counts"),
        ("Charts", "Bar chart by rhythm, Phase 1 histogram, and a line chart for one participant (pick from the list)"),
    ] + [(t, f"{TAB_TITLES[t]} — Part 1–25 x R1–R12, with participant means and column stats") for t in TAB_NAMES]
    for k, (tab, desc) in enumerate(entries, start=1):
        link = ws.cell(r + k, 1, tab)
        link.hyperlink = Hyperlink(ref=link.coordinate, location=f"'{tab}'!A1", display=tab)
        link.font = Font(color="1F524E", underline="single")
        link.border = BOX
        d = ws.cell(r + k, 2, desc)
        d.border = BOX

    ws.column_dimensions["A"].width = 22
    ws.column_dimensions["B"].width = 100


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def check_part1_matches(all_scores: dict[str, list[list[int | None]]]) -> None:
    """Sanity check: cohort 'Part 1' rows equal the single-participant snapshot CSVs."""
    ok = True
    for tab, _fname, _title, phase_key, label in TABLES:
        snap = read_snapshot_row(PART1_SNAPSHOTS[phase_key], label)
        if snap != all_scores[tab][0]:
            ok = False
            print(f"  [warn] Part 1 in '{tab}' differs from {PART1_SNAPSHOTS[phase_key].name} ({label})")
    print(
        "  Part 1 cohort rows match the snapshot CSVs."
        if ok
        else "  Part 1 mismatch — regenerate with: python tools/make_response_tables.py"
    )


def main() -> None:
    print(f"Reading demo CSVs from {COHORT_DIR.resolve()}")
    all_scores: dict[str, list[list[int | None]]] = {}
    for tab, fname, _title, _phase, _label in TABLES:
        all_scores[tab] = read_cohort(COHORT_DIR / fname)
    check_part1_matches(all_scores)

    wb = Workbook()
    build_summary_sheet(wb)
    stats_rows = build_stats_sheet(wb)
    build_charts_sheet(wb, stats_rows)
    for tab, _fname, title, _phase, _label in TABLES:
        build_data_sheet(wb, tab, title, all_scores[tab])

    # Tab order: Summary, Stats, Charts, then the 7 data tabs.
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    wb.save(OUT_PATH)

    print("\nWrote:")
    print(f"  {OUT_PATH.resolve()}")
    print(f"  tabs: {', '.join(wb.sheetnames)}")


if __name__ == "__main__":
    main()
