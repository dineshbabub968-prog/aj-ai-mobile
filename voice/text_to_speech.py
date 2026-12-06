"""
voice/text_to_speech.py

Cross-platform multi-persona TTS with instant stop_event cancellation.
Uses Microsoft Edge Neural voices (`edge-tts`) with winmm playback on Windows
and safe optional fallback on non-Windows/offline environments.
"""

from __future__ import annotations

import asyncio
import ctypes
import os
import re
import sys
import tempfile
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path

KEYRING_SERVICE = "AJ_AI_CrossPlatform"


class TextToSpeechError(Exception):
    """Raised when TTS fails."""


@dataclass(frozen=True)
class VoicePersona:
    id: str
    name: str
    tagline: str
    rate_offset: int
    edge_voice: str


VOICE_PERSONAS: dict[str, VoicePersona] = {
    "lyra": VoicePersona("lyra", "Lyra", "Warm, conversational & clear", 0, "en-US-AriaNeural"),
    "orion": VoicePersona("orion", "Orion", "Deep, calm & analytical", -12, "en-US-GuyNeural"),
    "nova": VoicePersona("nova", "Nova", "Bright, upbeat & energetic", 15, "en-US-JennyNeural"),
    "atlas": VoicePersona("atlas", "Atlas", "Steady, confident & crisp", 0, "en-IN-PrabhatNeural"),
    "vega": VoicePersona("vega", "Vega", "Soft, gentle & unhurried", -18, "en-IN-NeerjaNeural"),
    "echo": VoicePersona("echo", "Echo", "Balanced, fast & concise", 18, "en-GB-SoniaNeural"),
    "system": VoicePersona("system", "System Default", "Neutral standard voice", 0, "en-US-AvaNeural"),
}


def clean_text_for_speech(text: str) -> str:
    cleaned = re.sub(r"```[\s\S]*?```", " code block ", text)
    cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
    cleaned = re.sub(r"(?m)^\s*>+\s?", "", cleaned)
    cleaned = re.sub(r"[*_~#]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.strip()


def _play_mp3_windows(
    mp3_path: Path,
    volume_0_to_1: float,
    stop_event: threading.Event | None = None,
) -> None:
    mci = ctypes.windll.winmm.mciSendStringW
    alias = f"aj_xp_tts_{uuid.uuid4().hex[:10]}"

    def _cmd(s: str) -> int:
        return mci(s, None, 0, None)

    def _mode() -> str:
        buf = ctypes.create_unicode_buffer(64)
        if mci(f"status {alias} mode", buf, 64, None) == 0:
            return buf.value.strip().lower()
        return ""

    err = _cmd(f'open "{mp3_path}" type mpegvideo alias {alias}')
    if err != 0:
        raise TextToSpeechError(f"Audio open error {err}")
    try:
        vol_val = max(0, min(1000, int(round(volume_0_to_1 * 1000))))
        _cmd(f"setaudio {alias} volume to {vol_val}")
        if stop_event is None:
            _cmd(f"play {alias} wait")
            return
        if _cmd(f"play {alias}") != 0:
            return
        while not stop_event.is_set():
            if _mode() != "playing":
                break
            stop_event.wait(0.04)
        if stop_event.is_set():
            _cmd(f"stop {alias}")
    finally:
        _cmd(f"close {alias}")


class TextToSpeech:
    def __init__(
        self,
        rate: int = 175,
        volume: float = 0.8,
        enabled: bool = True,
        persona: str = "lyra",
        engine: str = "edge",
    ):
        self.rate = rate
        self.volume = volume
        self.enabled = enabled
        self.persona = persona if persona in VOICE_PERSONAS else "lyra"
        self.engine = engine if engine in ("edge", "sapi5", "off") else "edge"
        self._stop_event: threading.Event | None = None
        self._lock = threading.Lock()

    def stop(self) -> None:
        with self._lock:
            if self._stop_event is not None:
                self._stop_event.set()

    def speak(self, text: str, stop_event: threading.Event | None = None) -> None:
        if not self.enabled or self.engine == "off" or not text.strip():
            return
        spoken = clean_text_for_speech(text)
        if not spoken:
            return

        ev = stop_event or threading.Event()
        with self._lock:
            self._stop_event = ev

        try:
            if sys.platform == "win32" and self.engine == "edge":
                try:
                    self._speak_edge_windows(spoken, ev)
                    return
                except Exception:
                    if ev.is_set():
                        return
        finally:
            with self._lock:
                if self._stop_event is ev:
                    self._stop_event = None

    def _speak_edge_windows(self, text: str, stop_event: threading.Event) -> None:
        import edge_tts

        persona = VOICE_PERSONAS.get(self.persona, VOICE_PERSONAS["lyra"])
        effective_wpm = max(80, min(300, int(self.rate) + persona.rate_offset))
        pct = max(-40, min(60, round(((effective_wpm - 175) / 175.0) * 100)))
        rate_str = f"{pct:+d}%"

        tmp_fd, tmp_name = tempfile.mkstemp(suffix=".mp3")
        os.close(tmp_fd)
        tmp_path = Path(tmp_name)

        async def _synth() -> None:
            comm = edge_tts.Communicate(text, voice=persona.edge_voice, rate=rate_str)
            await comm.save(str(tmp_path))

        try:
            asyncio.run(_synth())
            if not stop_event.is_set():
                _play_mp3_windows(tmp_path, float(self.volume), stop_event=stop_event)
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
