"""Persistent, per-server question rotation.

Each Discord guild owns an independent shuffled deck. A whole game's questions
are reserved atomically so no question can repeat within that game, even when a
reservation crosses from the end of one deck cycle into the next.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import random
import sqlite3
import threading
from typing import Any, Callable, Mapping, Optional, Sequence, Tuple


QuestionPair = Mapping[str, str]
StateUpdater = Callable[
    [Optional["RotationState"]],
    Tuple["RotationState", Any],
]


def stable_question_id(question: QuestionPair) -> str:
    """Return an ID that stays stable when the question list is reordered."""
    normal = question["normal"]
    imposter = question["imposter"]
    payload = f"{normal}\0{imposter}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


@dataclass
class RotationState:
    remaining_ids: list[str]
    known_ids: list[str]
    last_question_id: Optional[str]
    cycle: int

    def to_json(self) -> str:
        return json.dumps(
            {
                "version": 1,
                "remaining_ids": self.remaining_ids,
                "known_ids": self.known_ids,
                "last_question_id": self.last_question_id,
                "cycle": self.cycle,
            },
            separators=(",", ":"),
        )

    @classmethod
    def from_json(cls, raw_state: str) -> "RotationState":
        try:
            data = json.loads(raw_state)
            remaining_ids = data["remaining_ids"]
            known_ids = data["known_ids"]
            last_question_id = data.get("last_question_id")
            cycle = data["cycle"]
        except (KeyError, TypeError, json.JSONDecodeError) as exc:
            raise ValueError("Stored question rotation state is invalid.") from exc

        if data.get("version") != 1:
            raise ValueError("Stored question rotation state has an unsupported version.")
        if (
            not isinstance(remaining_ids, list)
            or not all(isinstance(item, str) for item in remaining_ids)
            or len(remaining_ids) != len(set(remaining_ids))
        ):
            raise ValueError("Stored remaining question IDs are invalid.")
        if (
            not isinstance(known_ids, list)
            or not all(isinstance(item, str) for item in known_ids)
            or len(known_ids) != len(set(known_ids))
        ):
            raise ValueError("Stored known question IDs are invalid.")
        if last_question_id is not None and not isinstance(last_question_id, str):
            raise ValueError("Stored last question ID is invalid.")
        if not isinstance(cycle, int) or cycle < 1:
            raise ValueError("Stored question cycle is invalid.")

        return cls(
            remaining_ids=remaining_ids,
            known_ids=known_ids,
            last_question_id=last_question_id,
            cycle=cycle,
        )


class SQLiteRotationStore:
    """Atomically store guild rotation state in a SQLite database."""

    def __init__(self, database_path: str | os.PathLike[str]):
        if str(database_path) == ":memory:":
            raise ValueError(
                "Use a SQLite file path so question rotation can persist."
            )
        resolved_path = Path(database_path).expanduser().resolve()
        resolved_path.parent.mkdir(parents=True, exist_ok=True)
        self.database_path = str(resolved_path)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=30)
        connection.execute("PRAGMA busy_timeout = 30000")
        return connection

    def _initialize(self) -> None:
        connection = self._connect()
        try:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS question_rotation (
                    guild_id TEXT PRIMARY KEY,
                    state_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            connection.commit()
        finally:
            connection.close()

    def update(self, guild_id: int, updater: StateUpdater) -> Any:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT state_json FROM question_rotation WHERE guild_id = ?",
                (str(guild_id),),
            ).fetchone()
            state = RotationState.from_json(row[0]) if row else None
            new_state, result = updater(state)
            connection.execute(
                """
                INSERT INTO question_rotation (guild_id, state_json, updated_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(guild_id) DO UPDATE SET
                    state_json = excluded.state_json,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (str(guild_id), new_state.to_json()),
            )
            connection.commit()
            return result
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()


class PostgresRotationStore:
    """Atomically store guild rotation state in PostgreSQL."""

    def __init__(self, database_url: str):
        try:
            import psycopg
        except ImportError as exc:
            raise RuntimeError(
                "PostgreSQL question persistence requires psycopg. "
                "Install the dependencies from requirements.txt."
            ) from exc

        self._psycopg = psycopg
        self.database_url = database_url
        self._initialize()

    def _connect(self):
        return self._psycopg.connect(self.database_url)

    def _initialize(self) -> None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    CREATE TABLE IF NOT EXISTS question_rotation (
                        guild_id TEXT PRIMARY KEY,
                        state_json TEXT,
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )

    def update(self, guild_id: int, updater: StateUpdater) -> Any:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                guild_key = str(guild_id)
                cursor.execute(
                    """
                    INSERT INTO question_rotation (guild_id, state_json)
                    VALUES (%s, NULL)
                    ON CONFLICT (guild_id) DO NOTHING
                    """,
                    (guild_key,),
                )
                cursor.execute(
                    """
                    SELECT state_json
                    FROM question_rotation
                    WHERE guild_id = %s
                    FOR UPDATE
                    """,
                    (guild_key,),
                )
                row = cursor.fetchone()
                state = RotationState.from_json(row[0]) if row and row[0] else None
                new_state, result = updater(state)
                cursor.execute(
                    """
                    UPDATE question_rotation
                    SET state_json = %s, updated_at = CURRENT_TIMESTAMP
                    WHERE guild_id = %s
                    """,
                    (new_state.to_json(), guild_key),
                )
                return result


class QuestionRotation:
    """Reserve non-repeating questions from an independent deck per guild."""

    def __init__(
        self,
        questions: Sequence[QuestionPair],
        store: SQLiteRotationStore | PostgresRotationStore,
        rng: Optional[random.Random] = None,
    ):
        if not questions:
            raise ValueError("At least one question pair is required.")

        self._questions_by_id: dict[str, dict[str, str]] = {}
        self._question_ids: list[str] = []
        for index, question in enumerate(questions):
            if not isinstance(question, Mapping):
                raise ValueError(f"Question pair at index {index} must be a mapping.")
            normal = question.get("normal")
            imposter = question.get("imposter")
            if (
                not isinstance(normal, str)
                or not normal.strip()
                or not isinstance(imposter, str)
                or not imposter.strip()
            ):
                raise ValueError(
                    f"Question pair at index {index} needs non-empty normal and imposter text."
                )

            normalized = {"normal": normal, "imposter": imposter}
            question_id = stable_question_id(normalized)
            if question_id in self._questions_by_id:
                raise ValueError(f"Duplicate question pair at index {index}.")
            self._question_ids.append(question_id)
            self._questions_by_id[question_id] = normalized

        self._store = store
        self._rng = rng or random.SystemRandom()
        self._lock = threading.Lock()

    def reserve(self, guild_id: int, count: int) -> list[dict[str, str]]:
        """Atomically reserve a game's questions for one Discord guild."""
        if not isinstance(guild_id, int) or guild_id <= 0:
            raise ValueError("guild_id must be a positive integer.")
        if not isinstance(count, int) or count <= 0:
            raise ValueError("Question reservation count must be positive.")
        if count > len(self._question_ids):
            raise ValueError(
                "Cannot reserve more unique questions than the question bank contains."
            )

        with self._lock:
            return self._store.update(
                guild_id,
                lambda state: self._reserve_from_state(state, count),
            )

    def _reserve_from_state(
        self,
        state: Optional[RotationState],
        count: int,
    ) -> tuple[RotationState, list[dict[str, str]]]:
        if state is None:
            remaining = list(self._question_ids)
            self._rng.shuffle(remaining)
            state = RotationState(
                remaining_ids=remaining,
                known_ids=list(self._question_ids),
                last_question_id=None,
                cycle=1,
            )
        else:
            self._reconcile_question_bank(state)

        reserved_ids: list[str] = []
        while len(reserved_ids) < count:
            if not state.remaining_ids:
                self._refill_deck(state, set(reserved_ids))

            needed = count - len(reserved_ids)
            take = min(needed, len(state.remaining_ids))
            reserved_ids.extend(state.remaining_ids[:take])
            del state.remaining_ids[:take]

        if len(reserved_ids) != len(set(reserved_ids)):
            raise RuntimeError("Question reservation unexpectedly contained a duplicate.")

        state.last_question_id = reserved_ids[-1]
        reserved_questions = [
            dict(self._questions_by_id[question_id])
            for question_id in reserved_ids
        ]
        return state, reserved_questions

    def _reconcile_question_bank(self, state: RotationState) -> None:
        current_ids = set(self._question_ids)
        known_ids = set(state.known_ids)

        state.remaining_ids = [
            question_id
            for question_id in state.remaining_ids
            if question_id in current_ids
        ]
        added_ids = [
            question_id
            for question_id in self._question_ids
            if question_id not in known_ids
        ]
        if added_ids:
            state.remaining_ids.extend(added_ids)
            self._rng.shuffle(state.remaining_ids)

        state.known_ids = list(self._question_ids)
        if state.last_question_id not in current_ids:
            state.last_question_id = None

    def _refill_deck(
        self,
        state: RotationState,
        reserved_this_game: set[str],
    ) -> None:
        deck = list(self._question_ids)
        self._rng.shuffle(deck)

        # If one reservation crosses a cycle boundary, questions already reserved
        # for that game are placed at the back of the new deck.
        if reserved_this_game:
            deck = [
                question_id
                for question_id in deck
                if question_id not in reserved_this_game
            ] + [
                question_id
                for question_id in deck
                if question_id in reserved_this_game
            ]
        elif (
            len(deck) > 1
            and state.last_question_id is not None
            and deck[0] == state.last_question_id
        ):
            swap_index = next(
                index
                for index, question_id in enumerate(deck[1:], start=1)
                if question_id != state.last_question_id
            )
            deck[0], deck[swap_index] = deck[swap_index], deck[0]

        state.remaining_ids = deck
        state.known_ids = list(self._question_ids)
        state.cycle += 1


def create_question_rotation(
    questions: Sequence[QuestionPair],
) -> QuestionRotation:
    """Create the configured production rotation service."""
    database_url = (
        os.getenv("QUESTION_DATABASE_URL")
        or os.getenv("DATABASE_URL")
        or ""
    ).strip()
    if database_url:
        if database_url.startswith(("postgresql://", "postgres://")):
            store = PostgresRotationStore(database_url)
        else:
            raise ValueError(
                "QUESTION_DATABASE_URL/DATABASE_URL must be a PostgreSQL URL."
            )
    else:
        database_path = os.getenv(
            "QUESTION_STATE_DB_PATH",
            "data/question_rotation.db",
        )
        store = SQLiteRotationStore(database_path)

    return QuestionRotation(questions, store)
