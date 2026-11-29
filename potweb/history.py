"""SQLite log of status samples and commands sent to the pot."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Optional

# Columns kept for each status sample. Nothing identifying is stored.
SAMPLE_FIELDS = ("command_type", "preset", "error_code", "cook_time",
                 "warm_time", "delay_time", "pressure", "is_pressure",
                 "above_temp", "below_temp", "lid_is_open", "is_muted")

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS status_samples (
    id INTEGER PRIMARY KEY,
    ts REAL NOT NULL,
    {", ".join(f"{name}" for name in SAMPLE_FIELDS)}
);
CREATE INDEX IF NOT EXISTS status_samples_ts ON status_samples(ts);
CREATE TABLE IF NOT EXISTS commands (
    id INTEGER PRIMARY KEY,
    ts REAL NOT NULL,
    command TEXT NOT NULL,
    params TEXT NOT NULL,
    ok INTEGER NOT NULL,
    error TEXT
);
CREATE INDEX IF NOT EXISTS commands_ts ON commands(ts);
"""


class History:
    def __init__(self, path: Path, sample_every: float = 60.0,
                 keep_days: int = 30):
        self.path = path
        self.sample_every = sample_every
        self.keep_days = keep_days
        self._lock = threading.Lock()
        self._last_sample: Optional[tuple] = None
        self._last_sample_ts = 0.0
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.executescript(SCHEMA)
        self.prune()

    def prune(self):
        cutoff = time.time() - self.keep_days * 86400
        with self._lock, self._db:
            self._db.execute("DELETE FROM status_samples WHERE ts < ?", (cutoff,))
            self._db.execute("DELETE FROM commands WHERE ts < ?", (cutoff,))

    def record_status(self, status: dict[str, Any]):
        """Store a sample when something changed, or once a minute otherwise."""
        row = tuple(status.get(name) for name in SAMPLE_FIELDS)
        now = time.time()
        if row == self._last_sample and now - self._last_sample_ts < self.sample_every:
            return
        self._last_sample, self._last_sample_ts = row, now
        placeholders = ", ".join("?" for _ in SAMPLE_FIELDS)
        with self._lock, self._db:
            self._db.execute(
                f"INSERT INTO status_samples (ts, {', '.join(SAMPLE_FIELDS)}) "
                f"VALUES (?, {placeholders})", (now, *row))

    def record_command(self, command: str, params: dict[str, Any], *, ok: bool,
                       error: Optional[str] = None):
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO commands (ts, command, params, ok, error) "
                "VALUES (?, ?, ?, ?, ?)",
                (time.time(), command, json.dumps(params, sort_keys=True),
                 int(ok), error))

    def recent(self, commands: int = 50, samples: int = 100) -> dict[str, list]:
        with self._lock:
            cmd_rows = self._db.execute(
                "SELECT ts, command, params, ok, error FROM commands "
                "ORDER BY ts DESC LIMIT ?", (commands,)).fetchall()
            sample_rows = self._db.execute(
                f"SELECT ts, {', '.join(SAMPLE_FIELDS)} FROM status_samples "
                "ORDER BY ts DESC LIMIT ?", (samples,)).fetchall()
        return {
            "commands": [
                {"ts": ts, "command": c, "params": json.loads(p), "ok": bool(ok),
                 "error": e} for ts, c, p, ok, e in cmd_rows],
            "samples": [dict(zip(("ts", *SAMPLE_FIELDS), r)) for r in sample_rows],
        }
