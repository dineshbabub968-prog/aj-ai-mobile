"""
core/context_manager.py

Cross-platform short-term + SQLite-backed conversation context.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

from database.database import init_db
from database.models import (
    auto_title_conversation,
    get_or_create_latest_conversation,
    load_recent_turns,
    save_turn,
)

ORDINAL_WORDS = {
    "first": 0, "1st": 0, "one": 0,
    "second": 1, "2nd": 1, "two": 1,
    "third": 2, "3rd": 2, "three": 2,
    "fourth": 3, "4th": 3, "four": 3,
    "fifth": 4, "5th": 4, "five": 4,
    "last": -1,
}
DIGIT_INDEXES = {"1": 0, "2": 1, "3": 2, "4": 3, "5": 4}


@dataclass
class Turn:
    sender: str
    text: str
    timestamp: datetime = field(default_factory=datetime.now)


@dataclass
class ResultSet:
    topic: str
    items: list[str]


class ContextManager:
    def __init__(
        self,
        conversation_id: int | None = None,
        max_turns: int = 50,
        persist: bool = True,
    ):
        self.max_turns = max_turns
        self.persist = persist
        self.history: list[Turn] = []
        self.last_topic: str | None = None
        self.last_results: ResultSet | None = None
        self.conversation_id = conversation_id

        if self.persist:
            init_db()
            if self.conversation_id is None:
                self.conversation_id = get_or_create_latest_conversation()
            self._load_persisted_history()

    def switch_conversation(self, conversation_id: int) -> None:
        self.conversation_id = conversation_id
        self.history = []
        self.last_topic = None
        self.last_results = None
        if self.persist:
            self._load_persisted_history()

    def _load_persisted_history(self) -> None:
        stored = load_recent_turns(self.conversation_id, limit=self.max_turns)
        self.history = [
            Turn(sender=t.sender, text=t.text, timestamp=t.timestamp) for t in stored
        ]

    def add_user_message(self, text: str) -> None:
        is_first_message = self.persist and not self.history
        turn = Turn(sender="user", text=text)
        self.history.append(turn)
        self._trim()
        if self.persist:
            save_turn(self.conversation_id, turn.sender, turn.text, turn.timestamp)
            if is_first_message:
                auto_title_conversation(self.conversation_id, text)

    def add_ai_message(self, text: str) -> None:
        turn = Turn(sender="ai", text=text)
        self.history.append(turn)
        self._trim()
        if self.persist:
            save_turn(self.conversation_id, turn.sender, turn.text, turn.timestamp)

    def _trim(self) -> None:
        if len(self.history) > self.max_turns:
            self.history = self.history[-self.max_turns :]

    def set_last_results(self, topic: str, items: list[str]) -> None:
        self.last_topic = topic
        self.last_results = ResultSet(topic=topic, items=items)

    def get_last_results(self) -> ResultSet | None:
        return self.last_results

    def resolve_ordinal_reference(self, text: str) -> str | None:
        if not self.last_results or not self.last_results.items:
            return None
        tokens = re.findall(r"[a-z0-9]+", text.lower())
        items = self.last_results.items
        for token in tokens:
            if token in DIGIT_INDEXES:
                index = DIGIT_INDEXES[token]
            elif token in ORDINAL_WORDS:
                index = ORDINAL_WORDS[token]
            else:
                continue
            try:
                return items[index]
            except IndexError:
                return None
        return None

    def recent_history_text(self, n: int = 6) -> str:
        recent = self.history[-n:]
        return "\n".join(f"{turn.sender}: {turn.text}" for turn in recent)
