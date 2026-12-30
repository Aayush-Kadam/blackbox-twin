"""Append-only event evidence committed before the next interaction."""

import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4


def utc_now():
    return datetime.now(timezone.utc).isoformat()


class Recorder:
    def __init__(self, path: Path, metadata: dict):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version not in (0, 1):
            raise ValueError(f"Unsupported evidence DB version: {version}")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY, started TEXT, metadata TEXT, status TEXT);
            CREATE TABLE IF NOT EXISTS experiments (
                id TEXT PRIMARY KEY, run_id TEXT, phase TEXT, started TEXT,
                status TEXT, actions TEXT);
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY, experiment_id TEXT, kind TEXT,
                request TEXT, response TEXT, elapsed REAL, status TEXT);
            CREATE INDEX IF NOT EXISTS event_experiment ON events(experiment_id);
            CREATE TABLE IF NOT EXISTS artifacts (
                run_id TEXT, kind TEXT, content TEXT);
            PRAGMA user_version=1;
        """)
        self.run_id = str(uuid4())
        self.db.execute(
            "INSERT INTO runs VALUES (?,?,?,?)",
            (self.run_id, utc_now(), json.dumps(metadata), "running"),
        )
        self.db.commit()

    def begin(self, phase):
        exp = str(uuid4())
        self.db.execute(
            "INSERT INTO experiments VALUES (?,?,?,?,?,?)",
            (exp, self.run_id, phase, utc_now(), "running", "[]"),
        )
        self.db.commit()
        return exp

    def event(self, exp, kind, request, response, elapsed, status):
        self.db.execute(
            "INSERT INTO events(experiment_id,kind,request,response,elapsed,status) "
            "VALUES (?,?,?,?,?,?)",
            (exp, kind, json.dumps(request), json.dumps(response), elapsed, status),
        )
        self.db.commit()

    def finish(self, exp, actions, status):
        self.db.execute(
            "UPDATE experiments SET status=?,actions=? WHERE id=?",
            (status, json.dumps(actions), exp),
        )
        self.db.commit()

    def artifact(self, kind, content):
        self.db.execute(
            "INSERT INTO artifacts VALUES (?,?,?)", (self.run_id, kind, json.dumps(content))
        )
        self.db.commit()

    def close(self, status):
        self.db.execute("UPDATE runs SET status=? WHERE id=?", (status, self.run_id))
        self.db.commit()
        self.db.close()


def export_database(path: Path, destination: Path):
    source = path.resolve(strict=True)
    output = destination.resolve()
    protected = (
        source,
        *(source.with_name(source.name + suffix) for suffix in ("-wal", "-shm", "-journal")),
    )

    def reject_source_collision():
        if any(
            output == candidate
            or (output.exists() and candidate.exists() and candidate.samefile(output))
            for candidate in protected
        ):
            raise ValueError(
                "Export destination refers to the source database or its SQLite sidecar"
            )

    reject_source_collision()
    temporary = None
    try:
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            with NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=output.parent,
                prefix=".bbt-export-",
                suffix=".tmp",
                delete=False,
            ) as out:
                temporary = Path(out.name)
                for table, sql in (
                    ("runs", "SELECT * FROM runs"),
                    ("experiments", "SELECT * FROM experiments"),
                    ("events", "SELECT * FROM events"),
                    ("artifacts", "SELECT * FROM artifacts"),
                ):
                    for row in db.execute(sql):
                        out.write(json.dumps({"table": table, **dict(row)}) + "\n")
        reject_source_collision()
        os.replace(temporary, output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
