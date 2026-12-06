"""
core/timers.py

Pure-Python cross-platform timers & reminders (works on mobile & laptops).
"""

from __future__ import annotations

import re
import threading
from typing import Callable

TIMER_PATTERN = re.compile(
    r"^(?:please |can you |could you )?"
    r"(?:set\s+(?:a\s+)?timer\s+(?:for\s+)?|timer\s+(?:for\s+)?|remind\s+me\s+in\s+)"
    r"(?P<duration>.+?)"
    r"(?:\s+(?:to|for|called|named)\s+(?P<label>.+?))?[.!?]*$"
)

UNIT_SECONDS = {
    "second": 1, "seconds": 1, "sec": 1, "secs": 1, "s": 1,
    "minute": 60, "minutes": 60, "min": 60, "mins": 60, "m": 60,
    "hour": 3600, "hours": 3600, "hr": 3600, "hrs": 3600, "h": 3600,
}


def parse_timer_command(text: str) -> tuple[int, str] | None:
    match = TIMER_PATTERN.match(text.strip().lower())
    if not match:
        return None

    duration_str = match.group("duration") or ""
    label = (match.group("label") or "").strip()

    if not label:
        split_match = re.match(
            r"^(?P<dur>(?:\d+\s*(?:hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\s*(?:and\s*)?)+)\s+(?:to|for)\s+(?P<lbl>.+)$",
            duration_str,
        )
        if split_match:
            duration_str = split_match.group("dur")
            label = split_match.group("lbl").strip()

    parts = re.findall(r"(\d+)\s*([a-z]+)", duration_str)
    if not parts:
        return None

    total_seconds = 0
    for amount_str, unit in parts:
        mult = UNIT_SECONDS.get(unit)
        if mult is None:
            return None
        total_seconds += int(amount_str) * mult

    if total_seconds <= 0:
        return None
    return total_seconds, label or "Timer"


def format_duration(total_seconds: int) -> str:
    hours, rem = divmod(max(0, int(total_seconds)), 3600)
    minutes, seconds = divmod(rem, 60)
    chunks: list[str] = []
    if hours:
        chunks.append(f"{hours} hour{'s' if hours != 1 else ''}")
    if minutes:
        chunks.append(f"{minutes} minute{'s' if minutes != 1 else ''}")
    if seconds or not chunks:
        chunks.append(f"{seconds} second{'s' if seconds != 1 else ''}")
    return " ".join(chunks)


class TimerScheduler:
    def __init__(self, on_trigger: Callable[[str], None] | None = None):
        self._on_trigger = on_trigger
        self._lock = threading.Lock()
        self._next_id = 1
        self._timers: dict[int, tuple[str, threading.Timer]] = {}

    def set_callback(self, callback: Callable[[str], None]) -> None:
        self._on_trigger = callback

    def schedule(self, seconds: int, label: str = "Timer") -> int:
        with self._lock:
            tid = self._next_id
            self._next_id += 1

            def _fire() -> None:
                with self._lock:
                    self._timers.pop(tid, None)
                if self._on_trigger is not None:
                    self._on_trigger(label)

            t = threading.Timer(float(seconds), _fire)
            t.daemon = True
            self._timers[tid] = (label, t)
            t.start()
            return tid

    def list_active(self) -> list[tuple[int, str]]:
        with self._lock:
            return [(tid, lbl) for tid, (lbl, _) in self._timers.items()]

    def cancel_all(self) -> int:
        with self._lock:
            count = len(self._timers)
            for _lbl, t in self._timers.values():
                t.cancel()
            self._timers.clear()
            return count
