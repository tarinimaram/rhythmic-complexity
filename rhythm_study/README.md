# Rhythm Study

Tkinter app for a multi-phase rhythm complexity study (listen / rate / record).

## Setup

```bash
python3 -m venv .venv
./.venv/bin/python -m pip install -r requirements.txt
```

## Run the study

```bash
./.venv/bin/python main.py
```

## Folder map

| Path | What it is |
|------|------------|
| `main.py` | The study app |
| `audio/` | Trial stimuli (keep) |
| `beat_example/`, `rhythm_example/` | Optional instruction demo clips |
| `data/` | **Live** recordings + Phase 1 CSV (local; gitignored by default) |
| `tools/` | Offline helpers (DB rebuild, demo tables) |
| `demos/` | **Fake** admin UI + spreadsheet demos — deletable later |
| `docs/ARCHITECTURE.md` | Short data-flow / design notes |
| `rhythm_study.db` | Offline SQLite snapshot (gitignored by default) |

### Live vs demo

- **Live:** anything under `data/` created while running `main.py`.
- **Demo / fake:** everything under `demos/` (random spreadsheet numbers, admin mockup). Safe to delete `demos/` without breaking the app.

## Offline tools (optional)

Run from the project root:

```bash
# Rebuild SQLite from current data/ folders + Phase 1 CSV
./.venv/bin/python tools/build_database.py

# Regenerate fake demo CSVs (Part 1–25 snapshots)
./.venv/bin/python tools/make_response_tables.py

# Rebuild demo Excel stats workbook from those CSVs
./.venv/bin/python tools/make_stats_workbook.py

# Export Phase 1 rating grids from the DB
./.venv/bin/python tools/show_ratings_table.py
```

## Phase 2/3 instruction examples (optional)

Place **one** `.mp3` or `.wav` in each folder next to `main.py` (not used as study trials):

- `beat_rhythm_example/` — beat + rhythm together  
- `beat_example/` — beat only  
- `rhythm_example/` — rhythm only  

If a folder is empty or missing, that example button is disabled.

## Notes

- Phase 1 CSV (`data/responses_demo.csv`) is reset each time the app launches.
- The database is **not** updated live; run `tools/build_database.py` when you want a snapshot.
- Partner scoring algorithm is **not** connected yet.
