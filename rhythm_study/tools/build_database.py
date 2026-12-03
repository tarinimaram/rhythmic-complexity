"""
build_database.py — Rhythm Study Database Builder

Scans the existing data/ folder (phase_2_recordings, phase_3_recordings,
responses_demo.csv) and builds a single SQLite database that makes
everything queryable — no more digging through nested folders.

Usage (from project root):
    python tools/build_database.py

Safe to re-run: it clears and rebuilds the trials and phase1_ratings
tables each time, so it always reflects what's currently on disk.

Note: this is OFFLINE ingest — main.py does not write to the DB live.
"""

from __future__ import annotations

import csv
import re
import sqlite3
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = PROJECT_ROOT / "rhythm_study.db"
DATA_DIR = PROJECT_ROOT / "data"
PHASE1_CSV = DATA_DIR / "responses_demo.csv"

# Matches filenames like:
#   session_2026-06-10_135719_Phase2_12-8_R4_RhythmAlone_1of5.wav
#   offbeatR2_2026-06-10_142920_Phase3_12-8_R2_BeatAlone_3of5.wav
FILENAME_PATTERN = re.compile(
    r"^(?P<participant_id>.+)_Phase(?P<phase>\d+)_(?P<block>[\w-]+)_"
    r"(?P<rhythm_id>R\d+)_(?:RhythmAlone|BeatAlone)_(?P<attempt>\d+)of\d+\.wav$"
)


def create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        DROP TABLE IF EXISTS trials;
        DROP TABLE IF EXISTS phase1_ratings;

        CREATE TABLE trials (
            trial_id            INTEGER PRIMARY KEY AUTOINCREMENT,
            participant_id       TEXT,
            phase                INTEGER,
            block_key            TEXT,
            rhythm_id            TEXT,
            attempt_number       INTEGER,
            recording_filepath   TEXT UNIQUE,
            overall_pass         TEXT,
            ioi_pass_rate        REAL,
            ccf_peak             REAL,
            timestamp            TEXT
        );

        CREATE TABLE phase1_ratings (
            rating_id            INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id           TEXT,
            phase                TEXT,
            block_key            TEXT,
            block_name           TEXT,
            trial_number         INTEGER,
            trials_in_study      INTEGER,
            audio_file           TEXT,
            rating_1_to_5        INTEGER
        );
        """
    )
    conn.commit()


def ingest_recordings(conn: sqlite3.Connection, phase_dir: Path) -> int:
    """Walk a phase_N_recordings folder and insert one row per .wav found."""
    if not phase_dir.exists():
        return 0

    inserted = 0
    for wav_path in phase_dir.rglob("*.wav"):
        match = FILENAME_PATTERN.match(wav_path.name)
        if not match:
            print(f"  [skip] filename didn't match expected pattern: {wav_path.name}")
            continue

        conn.execute(
            """
            INSERT OR IGNORE INTO trials
                (participant_id, phase, block_key, rhythm_id, attempt_number,
                 recording_filepath, timestamp)
            VALUES (?, ?, ?, ?, ?, ?, datetime(?, 'unixepoch'))
            """,
            (
                match.group("participant_id"),
                int(match.group("phase")),
                match.group("block"),
                match.group("rhythm_id"),
                int(match.group("attempt")),
                str(wav_path),
                wav_path.stat().st_mtime,
            ),
        )
        inserted += 1

    conn.commit()
    return inserted


def ingest_phase1_csv(conn: sqlite3.Connection, csv_path: Path) -> int:
    if not csv_path.exists():
        print(f"  [skip] {csv_path} not found")
        return 0

    inserted = 0
    with csv_path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            conn.execute(
                """
                INSERT INTO phase1_ratings
                    (session_id, phase, block_key, block_name, trial_number,
                     trials_in_study, audio_file, rating_1_to_5)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row.get("session_id"),
                    row.get("phase"),
                    row.get("block_key"),
                    row.get("block_name"),
                    row.get("trial_number") or None,
                    row.get("trials_in_study") or None,
                    row.get("audio_file"),
                    row.get("rating_1_to_5") or None,
                ),
            )
            inserted += 1

    conn.commit()
    return inserted


def print_summary(conn: sqlite3.Connection) -> None:
    trial_count = conn.execute("SELECT COUNT(*) FROM trials").fetchone()[0]
    rating_count = conn.execute("SELECT COUNT(*) FROM phase1_ratings").fetchone()[0]
    participants = conn.execute(
        "SELECT DISTINCT participant_id FROM trials"
    ).fetchall()

    print("\n" + "=" * 50)
    print(" DATABASE BUILD COMPLETE")
    print("=" * 50)
    print(f" Phase 2/3 trials ingested : {trial_count}")
    print(f" Phase 1 ratings ingested  : {rating_count}")
    print(f" Distinct participants     : {len(participants)}")
    for (pid,) in participants:
        print(f"   - {pid}")
    print(f"\n Database saved to: {DB_PATH.resolve()}")
    print("=" * 50 + "\n")


def main() -> None:
    conn = sqlite3.connect(DB_PATH)
    create_schema(conn)

    print("Ingesting Phase 2 recordings...")
    p2 = ingest_recordings(conn, DATA_DIR / "phase_2_recordings")
    print(f"  -> {p2} rows inserted")

    print("Ingesting Phase 3 recordings...")
    p3 = ingest_recordings(conn, DATA_DIR / "phase_3_recordings")
    print(f"  -> {p3} rows inserted")

    print("Ingesting Phase 1 ratings CSV...")
    p1 = ingest_phase1_csv(conn, PHASE1_CSV)
    print(f"  -> {p1} rows inserted")

    print_summary(conn)
    conn.close()


if __name__ == "__main__":
    main()
