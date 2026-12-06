"""
core/settings_manager.py

Cross-platform user settings persisted to settings.json.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field, fields, replace
from pathlib import Path

from core.app_paths import get_settings_path

VALID_SEARCH_ENGINES = ("google", "bing", "duckduckgo")
VALID_VOICE_PERSONAS = ("lyra", "orion", "nova", "atlas", "vega", "echo", "system")
VALID_VOICE_ENGINES = ("edge", "sapi5", "off")
ALL_NEWS_CATEGORIES = (
    "politics",
    "business",
    "technology",
    "science",
    "education",
    "sports",
    "entertainment",
    "health",
    "crime",
    "weather",
    "local",
)

NAME_MAX_LENGTH = 20
DEFAULT_NAME = "Jarvis"


@dataclass
class Settings:
    voice_enabled: bool = True
    voice_persona: str = "lyra"
    voice_engine: str = "edge"
    speech_rate: int = 175
    speech_volume: int = 80

    ai_provider: str = "gemini"
    ai_model: str = ""
    ai_temperature: float = 0.4

    search_engine: str = "google"
    assistant_name: str = DEFAULT_NAME
    starfield_enabled: bool = True

    news_country: str = "India"
    news_state: str = ""
    news_city: str = ""
    news_categories: list[str] = field(default_factory=list)

    def normalized(self) -> "Settings":
        s = replace(self, news_categories=list(self.news_categories))
        s.voice_enabled = bool(s.voice_enabled)
        s.voice_persona = str(s.voice_persona or "lyra").strip().lower()
        if s.voice_persona not in VALID_VOICE_PERSONAS:
            s.voice_persona = "lyra"
        s.voice_engine = str(s.voice_engine or "edge").strip().lower()
        if s.voice_engine not in VALID_VOICE_ENGINES:
            s.voice_engine = "edge"
        s.speech_rate = _clamp_int(s.speech_rate, 80, 300, 175)
        s.speech_volume = _clamp_int(s.speech_volume, 0, 100, 80)

        s.ai_provider = str(s.ai_provider or "gemini").strip().lower()
        s.ai_model = str(s.ai_model or "").strip()
        try:
            s.ai_temperature = round(min(2.0, max(0.0, float(s.ai_temperature))), 2)
        except (TypeError, ValueError):
            s.ai_temperature = 0.4

        if s.search_engine not in VALID_SEARCH_ENGINES:
            s.search_engine = "google"

        name = re.sub(r"[^A-Za-z0-9 ]", "", str(s.assistant_name or "")).strip()
        s.assistant_name = name[:NAME_MAX_LENGTH].strip() or DEFAULT_NAME
        s.starfield_enabled = bool(s.starfield_enabled)

        s.news_country = str(s.news_country or "").strip()[:60]
        s.news_state = str(s.news_state or "").strip()[:60]
        s.news_city = str(s.news_city or "").strip()[:60]
        cats = s.news_categories if isinstance(s.news_categories, list) else []
        s.news_categories = [
            c for c in ALL_NEWS_CATEGORIES if c in {str(x).lower() for x in cats}
        ]
        return s

    def apply_from(self, other: "Settings") -> None:
        cleaned = other.normalized()
        for f in fields(self):
            value = getattr(cleaned, f.name)
            setattr(self, f.name, list(value) if isinstance(value, list) else value)

    def preferred_news_scope(self) -> str | None:
        if self.news_city:
            return " ".join(p for p in (self.news_city, self.news_state) if p)
        return self.news_state or self.news_country or None


def _clamp_int(value, low: int, high: int, default: int) -> int:
    try:
        return min(high, max(low, int(value)))
    except (TypeError, ValueError):
        return default


def load_settings(path: Path | None = None) -> Settings:
    target = path or get_settings_path()
    defaults = Settings()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return defaults
    if not isinstance(raw, dict):
        return defaults

    known = {f.name for f in fields(Settings)}
    values = {k: v for k, v in raw.items() if k in known}
    try:
        return Settings(**values).normalized()
    except TypeError:
        return defaults


def save_settings(settings: Settings, path: Path | None = None) -> None:
    target = path or get_settings_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    data = {f.name: getattr(settings, f.name) for f in fields(Settings)}
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, target)
