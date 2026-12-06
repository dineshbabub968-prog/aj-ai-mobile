"""
database/models.py

Data access for cross-platform multi-chat persistence.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from database.database import get_connection

DEFAULT_TITLE = "New Chat"
TITLE_MAX_LENGTH = 40


@dataclass
class StoredTurn:
    sender: str
    text: str
    timestamp: datetime


@dataclass
class ConversationSummary:
    id: int
    title: str
    created_at: datetime
    updated_at: datetime


def create_conversation(title: str = DEFAULT_TITLE) -> int:
    now = datetime.now().isoformat()
    with get_connection() as connection:
        cursor = connection.execute(
            "INSERT INTO conversations (title, created_at, updated_at) VALUES (?, ?, ?)",
            (title, now, now),
        )
        return cursor.lastrowid


def list_conversations() -> list[ConversationSummary]:
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT id, title, created_at, updated_at FROM conversations ORDER BY updated_at DESC"
        ).fetchall()

    return [
        ConversationSummary(
            id=row["id"],
            title=row["title"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )
        for row in rows
    ]


def get_or_create_latest_conversation() -> int:
    conversations = list_conversations()
    if conversations:
        return conversations[0].id
    return create_conversation()


def touch_conversation(conversation_id: int) -> None:
    with get_connection() as connection:
        connection.execute(
            "UPDATE conversations SET updated_at = ? WHERE id = ?",
            (datetime.now().isoformat(), conversation_id),
        )


def auto_title_conversation(conversation_id: int, candidate_text: str) -> None:
    title = candidate_text.strip().replace("\n", " ")
    if len(title) > TITLE_MAX_LENGTH:
        title = title[:TITLE_MAX_LENGTH].rstrip() + "…"
    if not title:
        return

    with get_connection() as connection:
        connection.execute(
            "UPDATE conversations SET title = ? WHERE id = ? AND title = ?",
            (title, conversation_id, DEFAULT_TITLE),
        )


def rename_conversation(conversation_id: int, title: str) -> None:
    with get_connection() as connection:
        connection.execute(
            "UPDATE conversations SET title = ? WHERE id = ?", (title, conversation_id)
        )


def delete_conversation(conversation_id: int) -> None:
    with get_connection() as connection:
        connection.execute(
            "DELETE FROM conversation_turns WHERE conversation_id = ?", (conversation_id,)
        )
        connection.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))


def save_turn(conversation_id: int, sender: str, text: str, timestamp: datetime) -> None:
    with get_connection() as connection:
        connection.execute(
            "INSERT INTO conversation_turns (conversation_id, sender, text, timestamp) "
            "VALUES (?, ?, ?, ?)",
            (conversation_id, sender, text, timestamp.isoformat()),
        )
    touch_conversation(conversation_id)


def load_recent_turns(conversation_id: int, limit: int = 50) -> list[StoredTurn]:
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT sender, text, timestamp FROM conversation_turns "
            "WHERE conversation_id = ? ORDER BY id DESC LIMIT ?",
            (conversation_id, limit),
        ).fetchall()

    turns = [
        StoredTurn(
            sender=row["sender"],
            text=row["text"],
            timestamp=datetime.fromisoformat(row["timestamp"]),
        )
        for row in rows
    ]
    turns.reverse()
    return turns
