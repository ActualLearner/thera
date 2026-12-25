"""Every goal and what came of it, in a SQLite file that never leaves the machine."""

import sqlite3
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

import msgspec

from thera.protocol import Turn

_SCHEMA = """
CREATE TABLE IF NOT EXISTS turns (
    id TEXT PRIMARY KEY,
    started_at REAL NOT NULL,
    goal TEXT NOT NULL,
    state TEXT NOT NULL,
    turn TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS turns_by_time ON turns (started_at DESC);
CREATE VIRTUAL TABLE IF NOT EXISTS words USING fts5 (id UNINDEXED, text);
"""
_COMMON_WORDS = frozenset(
    "a again an and at for from go i in it last me my of on open please the that this to up "
    "was what when which with yesterday today you".split()
)


class HistoryStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._db = sqlite3.connect(path, isolation_level=None)
        path.chmod(0o600)
        # Overwrite what is deleted, in the pages of the file and in the word index.
        self._db.execute("PRAGMA secure_delete = ON")
        self._db.executescript(_SCHEMA)
        self._db.execute("INSERT INTO words (words, rank) VALUES ('secure-delete', 1)")

    def close(self) -> None:
        self._db.close()

    def add(self, turn: Turn) -> None:
        text = "\n".join([turn.goal, turn.reply, *(step.label for step in turn.steps)])
        with self._db:
            self._db.execute(
                "INSERT INTO turns VALUES (?, ?, ?, ?, ?)",
                (turn.id, turn.started_at, turn.goal, turn.state, msgspec.json.encode(turn)),
            )
            self._db.execute("INSERT INTO words VALUES (?, ?)", (turn.id, text))

    def delete(self, identifier: str) -> None:
        with self._db:
            self._db.execute("DELETE FROM turns WHERE id = ?", (identifier,))
            self._db.execute("DELETE FROM words WHERE id = ?", (identifier,))

    def clear(self) -> None:
        """Forget everything."""
        with self._db:
            self._db.execute("DELETE FROM turns")
            self._db.execute("DELETE FROM words")
        self._db.execute("VACUUM")

    def total(self) -> int:
        return int(self._db.execute("SELECT count(*) FROM turns").fetchone()[0])

    def search(self, query: str = "", limit: int = 200) -> list[Turn]:
        """Turns whose goal, reply or steps have words starting like the query's."""
        words = [f'"{word}"*' for word in _words(query)]
        if query.strip() and not words:
            return []
        return self._read(" ".join(words), limit)

    def recall(self, goal: str, recent: int = 6, matching: int = 4) -> list[str]:
        """Earlier goals worth telling the planner about, oldest first, one line each."""
        turns = {turn.id: turn for turn in self._read("", recent)}
        words = [f'"{word}"' for word in _words(goal) if word not in _COMMON_WORDS]
        if words:
            turns |= {turn.id: turn for turn in self._read(" OR ".join(words), matching)}
        return [_line(turn) for turn in sorted(turns.values(), key=lambda t: t.started_at)]

    def _read(self, match: str, limit: int) -> list[Turn]:
        where = "WHERE id IN (SELECT id FROM words WHERE words MATCH ?)" if match else ""
        parameters: Sequence[object] = (match, limit) if match else (limit,)
        rows = self._db.execute(
            f"SELECT turn FROM turns {where} ORDER BY started_at DESC LIMIT ?",  # noqa: S608 - fixed text
            parameters,
        )
        return [msgspec.json.decode(row[0], type=Turn) for row in rows]


def _words(text: str) -> list[str]:
    return "".join(c if c.isalnum() else " " for c in text.casefold()).split()


def _line(turn: Turn) -> str:
    when = datetime.fromtimestamp(turn.started_at).strftime("%a %Y-%m-%d %H:%M")
    did = "; ".join(step.label for step in turn.steps if step.state == "done")
    outcome = did or turn.reply or turn.error
    return f"{when} “{turn.goal[:120]}” → {turn.state}: {outcome[:200]}"
