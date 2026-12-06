"""
core/command_router.py

Cross-platform command router supporting:
  - Social greetings, thanks, farewells
  - Cross-platform timers & reminders
  - Device info (CPU, RAM, disk, battery when supported)
  - Web search & Google News with clickable in-app cards + browser launch URL
  - Ordinal follow-ups
  - Streaming multimodal LLM fallback (Gemini / Groq / OpenAI)
"""

from __future__ import annotations

import re
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ai.llm import BaseLLM, LLMError, get_api_key, get_llm
from core.attachments import prepare_attachments
from core.context_manager import ContextManager
from core.settings_manager import Settings
from core.timers import TimerScheduler, format_duration, parse_timer_command
from web.news import CATEGORY_KEYWORDS, fetch_news_headlines, news_url
from web.search import build_search_url, fetch_search_results

GREETINGS = {"hi", "hello", "hey"}
THANKS = {"thanks", "thank you"}
FAREWELLS = {"bye", "goodbye", "see you", "exit", "quit"}

ENGINE_LABELS = {
    "google": "Google",
    "youtube": "YouTube",
    "bing": "Bing",
    "duckduckgo": "DuckDuckGo",
}

SEARCH_PATTERN = re.compile(
    r"^(?:can you |could you |please )?"
    r"search"
    r"(?:\s+(?P<engine_before>google|youtube|bing|duckduckgo))?"
    r"\s+for\s+"
    r"(?P<query>.+?)"
    r"(?:\s+on\s+(?P<engine_after>google|youtube|bing|duckduckgo))?"
    r"[.!?]*$"
)

FIND_INFO_PATTERN = re.compile(
    r"^(?:can you |could you |please )?"
    r"find\s+(?:information|info)\s+about\s+"
    r"(?P<query>.+?)"
    r"[.!?]*$"
)

NEWS_FILLER_WORDS = {
    "whats", "what's", "what", "is", "today's", "todays", "give", "me",
    "show", "please", "can", "you", "could", "the", "latest", "happening",
    "from", "with", "in", "today", "of", "current", "news", "district",
    "state", "city",
}
FOLLOWUP_FILLER_WORDS = {"what", "about", "and", "also", "then", "what's", "whats", "how", "now"}
FOLLOWUP_STARTERS = ("what about", "how about", "and ", "also ", "now ")
QUESTION_WORDS = {
    "what", "how", "why", "who", "when", "where", "which", "is", "are", "can",
    "could", "does", "do", "did", "will", "explain", "tell", "define", "show",
    "give", "find", "search", "open",
}


@dataclass
class RouterResponse:
    text: str
    sources: list[str] | None = None
    cards: list[dict] | None = None
    open_url: str | None = None


class CommandRouter:
    def __init__(
        self,
        context: ContextManager,
        settings: Settings | None = None,
        timer_scheduler: TimerScheduler | None = None,
    ):
        self.context = context
        self.settings = settings if settings is not None else Settings()
        self.timer_scheduler = timer_scheduler
        self._last_news_category: str | None = None
        self._llm: BaseLLM | None = None
        self._llm_cache_key: tuple | None = None

    def reset_for_new_conversation(self) -> None:
        self._last_news_category = None

    def handle(
        self,
        text: str,
        attachments: list[str] | None = None,
        on_chunk: Callable[[str], None] | None = None,
        stop_event: threading.Event | None = None,
    ) -> RouterResponse:
        user_log = text
        if attachments:
            names = ", ".join(Path(p).name for p in attachments)
            user_log = f"{text}\n[Attached: {names}]" if text.strip() else f"[Attached: {names}]"
        self.context.add_user_message(user_log)
        response = self._route(
            text, attachments=attachments, on_chunk=on_chunk, stop_event=stop_event
        )
        self.context.add_ai_message(response.text)
        return response

    def _route(
        self,
        text: str,
        attachments: list[str] | None = None,
        on_chunk: Callable[[str], None] | None = None,
        stop_event: threading.Event | None = None,
    ) -> RouterResponse:
        if attachments:
            return self._try_ai_answer(
                text or "Please inspect the attached file(s).",
                attachments=attachments,
                on_chunk=on_chunk,
                stop_event=stop_event,
            )

        lowered = text.strip().lower()
        normalized_phrase = re.sub(r"[.!?,]+$", "", lowered).strip()

        name = self.settings.assistant_name.strip().lower()
        if normalized_phrase in GREETINGS or normalized_phrase in {f"hey {name}", f"hi {name}"}:
            return RouterResponse("Hey! What can I help with?")
        if normalized_phrase in THANKS or normalized_phrase == f"thanks {name}":
            return RouterResponse("Anytime.")
        if normalized_phrase in FAREWELLS:
            return RouterResponse("See you later.")

        timer_resp = self._try_timer(lowered)
        if timer_resp is not None:
            return timer_resp

        sys_resp = self._try_system_info(lowered)
        if sys_resp is not None:
            return sys_resp

        search_resp = self._try_web_search(lowered)
        if search_resp is not None:
            return search_resp

        news_resp = self._try_news(lowered)
        if news_resp is not None:
            return news_resp

        news_follow = self._try_news_followup(lowered)
        if news_follow is not None:
            return news_follow

        ordinal = self.context.resolve_ordinal_reference(lowered)
        if ordinal is not None:
            return RouterResponse(f"Sure — more on that: {ordinal}")

        return self._try_ai_answer(text, on_chunk=on_chunk, stop_event=stop_event)

    def _try_timer(self, lowered_text: str) -> RouterResponse | None:
        if re.match(r"^(?:list|show)\s+(?:my\s+)?(?:active\s+)?(?:timers|reminders)[.!?]*$", lowered_text):
            if self.timer_scheduler is None:
                return RouterResponse("Timers are unavailable right now.")
            active = self.timer_scheduler.list_active()
            if not active:
                return RouterResponse("You have no active timers.")
            return RouterResponse("Active timers:\n" + "\n".join(f"- #{tid}: {lbl}" for tid, lbl in active))

        if re.match(r"^cancel\s+(?:all\s+)?(?:my\s+)?(?:timers|reminders)[.!?]*$", lowered_text):
            if self.timer_scheduler is None:
                return RouterResponse("Timers are unavailable right now.")
            count = self.timer_scheduler.cancel_all()
            return RouterResponse(
                f"Cancelled {count} timer{'s' if count != 1 else ''}." if count else "No active timers to cancel."
            )

        parsed = parse_timer_command(lowered_text)
        if parsed is None:
            return None
        seconds, label = parsed
        if self.timer_scheduler is not None:
            self.timer_scheduler.schedule(seconds, label)
        return RouterResponse(f"Timer set for {format_duration(seconds)} — {label}.")

    def _try_system_info(self, lowered_text: str) -> RouterResponse | None:
        words = set(re.findall(r"[a-z]+", lowered_text))
        if not (words & {"ram", "memory", "cpu", "processor", "storage", "disk", "space", "battery"}):
            return None
        try:
            import psutil
        except ImportError:
            return RouterResponse("System metrics aren't supported on this device.")

        if words & {"ram", "memory"}:
            mem = psutil.virtual_memory()
            return RouterResponse(
                f"Memory usage is {mem.percent:.0f}% — {mem.used / (1024**3):.1f} of {mem.total / (1024**3):.1f} GB."
            )
        if words & {"cpu", "processor"}:
            return RouterResponse(f"CPU usage is currently about {psutil.cpu_percent(interval=0.3):.0f}%.")
        if words & {"storage", "disk", "space"}:
            root = "C:\\" if sys.platform == "win32" else "/"
            usage = psutil.disk_usage(root)
            return RouterResponse(
                f"Storage usage is {usage.percent:.0f}% — {usage.free / (1024**3):.1f} GB free out of {usage.total / (1024**3):.1f} GB."
            )
        if words & {"battery"}:
            bat = psutil.sensors_battery()
            if bat is None:
                return RouterResponse("No battery sensor detected on this device.")
            state = "charging" if bat.power_plugged else "on battery"
            return RouterResponse(f"Battery is at {bat.percent:.0f}% ({state}).")
        return None

    def _try_web_search(self, lowered_text: str) -> RouterResponse | None:
        query = None
        engine = self.settings.search_engine
        match = SEARCH_PATTERN.match(lowered_text)
        if match:
            query = match.group("query").strip()
            engine = match.group("engine_before") or match.group("engine_after") or engine
        else:
            match = FIND_INFO_PATTERN.match(lowered_text)
            if match:
                query = match.group("query").strip()

        if not query:
            return None

        url = build_search_url(query, engine)
        cards = fetch_search_results(query, engine=engine)
        label = ENGINE_LABELS.get(engine, engine.title())
        summary = f'Search results on {label} for "{query}":'
        if cards and cards[0].get("subtitle") and cards[0]["subtitle"] != f"Open on {engine.title()}":
            summary += f"\n\n**{cards[0]['title']}**\n{cards[0]['subtitle']}"
        return RouterResponse(summary, sources=[label], cards=cards, open_url=url)

    def _try_news(self, lowered_text: str) -> RouterResponse | None:
        words = re.findall(r"[a-z']+", lowered_text)
        if "news" not in words and not lowered_text.startswith(
            ("what's happening", "whats happening", "what is happening")
        ):
            return None

        remaining = [t for t in words if t not in NEWS_FILLER_WORDS]
        category = None
        scope_tokens = []
        for token in remaining:
            if token in CATEGORY_KEYWORDS and category is None:
                category = token
            else:
                scope_tokens.append(token)
        scope = " ".join(scope_tokens) if scope_tokens else None

        categories = None
        if scope is None and category is None:
            scope = self.settings.preferred_news_scope()
            categories = self.settings.news_categories or None

        return self._build_news_response(scope, category, categories)

    def _try_news_followup(self, lowered_text: str) -> RouterResponse | None:
        if not (self.context.last_topic and self.context.last_topic.startswith("news")):
            return None
        words = lowered_text.split()
        if not words:
            return None
        if lowered_text.startswith(FOLLOWUP_STARTERS):
            if len(words) > 6:
                return None
        elif len(words) > 3 or words[0] in QUESTION_WORDS:
            return None

        tokens = re.findall(r"[a-z']+", lowered_text)
        remaining = [t for t in tokens if t not in FOLLOWUP_FILLER_WORDS]
        if not remaining:
            return None
        return self._build_news_response(" ".join(remaining), self._last_news_category)

    def _build_news_response(
        self,
        scope: str | None,
        category: str | None,
        categories: list[str] | None = None,
    ) -> RouterResponse:
        self._last_news_category = category
        self.context.last_topic = f"news:{scope or category or 'top'}"
        url = news_url(scope=scope, category=category, categories=categories)
        cards = fetch_news_headlines(scope=scope, category=category, categories=categories)
        topic_words = category or (", ".join(categories) if categories else None)
        description = " ".join(part for part in (scope, topic_words) if part) or "the latest"
        text = f"Latest headlines on {description}:"
        if cards:
            text += "\n\n" + "\n".join(f"- **{c['title']}**" for c in cards[:3])
        else:
            text = f"Open Google News for {description} using the link below."
            cards = [{"title": f"Google News: {description}", "subtitle": "Open in browser", "url": url}]
        return RouterResponse(text, sources=["Google News"], cards=cards)

    def _system_prompt(self) -> str:
        return (
            f"You are {self.settings.assistant_name}, a helpful cross-platform AI assistant. "
            "Keep answers clear, accurate, and well-structured."
        )

    def _try_ai_answer(
        self,
        text: str,
        attachments: list[str] | None = None,
        on_chunk: Callable[[str], None] | None = None,
        stop_event: threading.Event | None = None,
    ) -> RouterResponse:
        try:
            llm = self._get_llm()
            prepared = prepare_attachments(attachments)

            history_text = self.context.recent_history_text(n=8)
            system_prompt = self._system_prompt()
            if history_text:
                system_prompt += "\n\nRecent conversation for context:\n" + history_text

            prompt = text
            if prepared.context_text:
                prompt = f"{text}\n\n{prepared.context_text}"
            if prepared.warnings:
                prompt += "\n\nNotes: " + "; ".join(prepared.warnings)

            if on_chunk is not None:
                parts: list[str] = []
                for chunk in llm.ask_stream(
                    prompt,
                    system=system_prompt,
                    images=prepared.images or None,
                    stop_event=stop_event,
                ):
                    parts.append(chunk)
                    on_chunk(chunk)
                answer = "".join(parts).strip()
                if stop_event is not None and stop_event.is_set():
                    answer = (answer + "\n\n*(stopped)*").strip() if answer else "*(stopped)*"
                elif not answer:
                    answer = "I didn't get a response from the AI service."
            else:
                answer = llm.ask(
                    prompt,
                    system=system_prompt,
                    images=prepared.images or None,
                )
        except LLMError as exc:
            return RouterResponse(str(exc))

        return RouterResponse(answer)

    def _get_llm(self) -> BaseLLM:
        s = self.settings
        cache_key = (s.ai_provider, s.ai_model, s.ai_temperature, get_api_key(s.ai_provider))
        if self._llm is None or self._llm_cache_key != cache_key:
            self._llm = get_llm(s)
            self._llm_cache_key = cache_key
        return self._llm
