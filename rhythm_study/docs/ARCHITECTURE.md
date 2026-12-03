# Architecture (short map)

## What runs the study

- **`main.py`** — Tkinter app (Day 1/2, Phase 1 ratings, Phase 2/3 record).
- **`audio/`** + optional `*_example/` folders — stimuli the app plays.
- **`data/`** — live outputs written by the app (recordings + Phase 1 CSV).

Launch from project root:

```bash
./.venv/bin/python main.py
```

## Data flow (today)

```
Participant uses main.py
        │
        ├─ Phase 1 ratings  → data/responses_demo.csv (+ HTML table)
        ├─ Phase 2 wavs     → data/phase_2_recordings/<session>/…
        └─ Phase 3 wavs     → data/phase_3_recordings/<session>/…

Optionally (manual, offline):
        python tools/build_database.py
                → rhythm_study.db  (trials + phase1_ratings)
```

**Important:** the database is **offline**. `main.py` does not write to SQLite while someone is testing. Analysis columns on `trials` (e.g. IOI / CCF) exist in the schema but are empty until a scoring algorithm is connected later.

## Demos (fake — safe to delete)

| Path | What it is |
|------|------------|
| `demos/admin_ui/` | Visual admin mockup (no real data) |
| `demos/response_tables/` | Fake Part 1–25 CSV snapshots + Excel stats workbook |

Deleting the whole **`demos/`** folder does **not** break `main.py`.

Rebuild demo CSVs / workbook (optional):

```bash
./.venv/bin/python tools/make_response_tables.py
./.venv/bin/python tools/make_stats_workbook.py
```

## Offline tools

| Script | Purpose |
|--------|---------|
| `tools/build_database.py` | Ingest live `data/` + Phase 1 CSV → `rhythm_study.db` |
| `tools/make_response_tables.py` | Generate fake demo CSVs under `demos/response_tables/` |
| `tools/make_stats_workbook.py` | Build demo Excel stats/charts from those CSVs |
| `tools/show_ratings_table.py` | Export Phase 1 rating grids from the DB → `tables/` |

## Later (not built yet)

- Partner algorithm: analyze Phase 2/3 recordings and fill trial scores.
- Durable Phase 1 CSVs (currently wiped on each app launch).
- Live DB writes or admin UI wired to real data.
