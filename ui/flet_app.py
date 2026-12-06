"""
ui/flet_app.py

Cross-platform Gemini-inspired / ChatGPT-level interface built with Flet 1.1+
(Flutter rendering for Windows, macOS, Linux, Android, iOS, and Mobile Web/PWA).

Features:
  - Responsive layout: persistent collapsible sidebar on laptops/tablets,
    slide-out NavigationDrawer on mobile phones
  - Live animated cosmic starfield & Aurora glow background (toggleable)
  - Real-time streaming AI responses with Stop Generating button
  - File & image attachments (images, PDFs, text/code) via FilePicker
  - Clickable News/Search cards, Copy, Listen (with instant Mute stop),
    Regenerate, and Edit Prompt actions
  - 1-click AI Provider Switcher (Gemini / Groq / OpenAI) + Voice Persona picker
  - Full Settings dialog (AI provider/model/key + test connection, Voice, Search, News)
"""

from __future__ import annotations

import asyncio
import math
import random
import threading
from pathlib import Path

import flet as ft

from ai.llm import (
    PROVIDER_MODEL_SUGGESTIONS,
    PROVIDERS,
    LLMError,
    build_llm,
    delete_api_key,
    get_api_key_source,
    set_api_key,
)
from core.command_router import CommandRouter, RouterResponse
from core.context_manager import ContextManager
from core.settings_manager import Settings, load_settings, save_settings
from core.timers import TimerScheduler
from database.models import (
    create_conversation,
    delete_conversation,
    get_or_create_latest_conversation,
    list_conversations,
    rename_conversation,
)
from voice.text_to_speech import VOICE_PERSONAS, TextToSpeech

BG_TOP = "#060911"
BG_MID = "#0b1120"
BG_BOTTOM = "#10172a"
SIDEBAR_BG = "#E00D111C"
SURFACE_BG = "#D6181E2C"
ELEVATED_BG = "#E821293C"
USER_BUBBLE_BG = "#E0232C42"
AI_CARD_BG = "#B8101522"
BORDER_COLOR = "#273149"
ACCENT_CYAN = "#38bdf8"
ACCENT_INDIGO = "#818cf8"
ACCENT_TEAL = "#2dd4bf"
TEXT_COLOR = "#eef2f7"
SUBTEXT_COLOR = "#94a3b8"
ERROR_COLOR = "#f87171"
OK_COLOR = "#4ade80"

QUICK_SUGGESTIONS = [
    ("System Health", "What's my CPU and RAM usage?"),
    ("Tech News", "What's today's technology news?"),
    ("Set 5m Timer", "Set a timer for 5 minutes to stretch"),
    ("Explain AI", "Explain how modern AI assistants work in 3 bullets"),
]


class StarfieldOverlay:
    """Lightweight animated star dots rendered over the cosmic gradient background."""

    def __init__(self, count: int = 38):
        self._rng = random.Random(42)
        self._stars: list[dict] = []
        self._controls: list[ft.Control] = []
        palette = ["#e2eeff", "#bae6fd", "#c7d2fe", "#99f6e4"]
        for _ in range(count):
            depth = self._rng.uniform(0.3, 1.0)
            size = 1.5 + depth * 2.2
            x = self._rng.uniform(10, 1300)
            y = self._rng.uniform(10, 820)
            dot = ft.Container(
                width=size,
                height=size,
                border_radius=size / 2,
                bgcolor=self._rng.choice(palette),
                left=x,
                top=y,
                opacity=0.45,
                animate_opacity=600,
                animate_position=1200,
            )
            self._stars.append(
                {
                    "dot": dot,
                    "phase": self._rng.uniform(0, math.tau),
                    "speed": self._rng.uniform(0.4, 1.1),
                    "x": x,
                    "y": y,
                }
            )
            self._controls.append(dot)

        self.stack = ft.Stack(
            expand=True,
            controls=[
                # Subtle Aurora glows
                ft.Container(
                    width=420,
                    height=420,
                    left=-80,
                    top=-90,
                    border_radius=210,
                    bgcolor=ft.Colors.with_opacity(0.08, ACCENT_CYAN),
                ),
                ft.Container(
                    width=460,
                    height=460,
                    right=-100,
                    bottom=-110,
                    border_radius=230,
                    bgcolor=ft.Colors.with_opacity(0.09, ACCENT_INDIGO),
                ),
                *self._controls,
            ],
        )

    def set_enabled(self, enabled: bool) -> None:
        for s in self._stars:
            s["dot"].visible = enabled

    def tick(self, step: float) -> None:
        for s in self._stars:
            if not s["dot"].visible:
                continue
            pulse = 0.25 + 0.65 * (0.5 + 0.5 * math.sin(step * s["speed"] + s["phase"]))
            s["dot"].opacity = round(pulse, 2)


async def run_app(page: ft.Page) -> None:
    settings = load_settings()
    context = ContextManager()
    timers = TimerScheduler()
    router = CommandRouter(context, settings, timer_scheduler=timers)
    tts = TextToSpeech(
        rate=settings.speech_rate,
        volume=settings.speech_volume / 100,
        enabled=settings.voice_enabled,
        persona=settings.voice_persona,
        engine=settings.voice_engine,
    )

    page.title = f"{settings.assistant_name} AI"
    page.theme_mode = ft.ThemeMode.DARK
    page.bgcolor = BG_TOP
    page.padding = 0

    state: dict = {
        "busy": False,
        "stop_event": None,
        "last_prompt": None,
        "attachments": [],
        "sidebar_open": True,
        "search_query": "",
        "tts_thread": None,
        "alive": True,
    }

    clipboard_svc = ft.Clipboard()
    url_svc = ft.UrlLauncher()
    file_picker = ft.FilePicker()

    def notify(msg: str) -> None:
        page.show_dialog(ft.SnackBar(content=ft.Text(msg, color=TEXT_COLOR), bgcolor=ELEVATED_BG))
        page.update()

    async def copy_text_async(text: str) -> None:
        await clipboard_svc.set(text)
        notify("Copied to clipboard")

    async def open_url_async(url: str) -> None:
        await url_svc.launch_url(url)

    def stop_tts() -> None:
        tts.stop()

    def speak_async(text: str) -> None:
        if not tts.enabled or tts.engine == "off" or not text.strip():
            return
        stop_tts()
        threading.Thread(target=tts.speak, args=(text,), daemon=True).start()

    # ------------------------------------------------------------------ #
    # UI state containers
    # ------------------------------------------------------------------ #
    starfield = StarfieldOverlay()
    starfield.set_enabled(settings.starfield_enabled)

    chat_list = ft.ListView(expand=True, spacing=12, padding=ft.Padding.symmetric(horizontal=14, vertical=10), auto_scroll=True)
    status_pill = ft.Container(
        padding=ft.Padding.symmetric(horizontal=10, vertical=4),
        border_radius=12,
        bgcolor=SURFACE_BG,
        border=ft.Border.all(1, BORDER_COLOR),
        content=ft.Text("● READY", size=11, weight=ft.FontWeight.BOLD, color=SUBTEXT_COLOR),
    )

    def set_status(label: str, color: str = SUBTEXT_COLOR) -> None:
        status_pill.content = ft.Text(f"● {label}", size=11, weight=ft.FontWeight.BOLD, color=color)

    hero_title = ft.Text(
        f"Hello, I'm {settings.assistant_name}",
        size=26,
        weight=ft.FontWeight.BOLD,
        color=TEXT_COLOR,
        text_align=ft.TextAlign.CENTER,
    )

    def _on_chip_click(prompt: str):
        async def _handler(_e):
            await submit_prompt(prompt)
        return _handler

    suggestion_cards = ft.ResponsiveRow(
        spacing=10,
        run_spacing=10,
        alignment=ft.MainAxisAlignment.CENTER,
        controls=[
            ft.Container(
                col={"xs": 12, "sm": 6},
                bgcolor=SURFACE_BG,
                border=ft.Border.all(1, BORDER_COLOR),
                border_radius=14,
                padding=12,
                ink=True,
                on_click=_on_chip_click(prompt),
                content=ft.Column(
                    spacing=3,
                    controls=[
                        ft.Text(f"✦  {title}", size=13, weight=ft.FontWeight.W_600, color=ACCENT_CYAN),
                        ft.Text(prompt, size=12, color=SUBTEXT_COLOR),
                    ],
                ),
            )
            for title, prompt in QUICK_SUGGESTIONS
        ],
    )

    welcome_hero = ft.Container(
        expand=True,
        alignment=ft.Alignment.CENTER,
        padding=24,
        content=ft.Column(
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            alignment=ft.MainAxisAlignment.CENTER,
            spacing=14,
            controls=[
                ft.Container(
                    width=60,
                    height=60,
                    border_radius=30,
                    alignment=ft.Alignment.CENTER,
                    gradient=ft.LinearGradient(colors=[ACCENT_CYAN, ACCENT_INDIGO, ACCENT_TEAL]),
                    content=ft.Text("✦", size=28, weight=ft.FontWeight.BOLD, color="#090d16"),
                ),
                hero_title,
                ft.Text(
                    "Runs across mobile & laptops · Streaming Gemini/Groq/OpenAI, attachments, timers & news.",
                    size=13,
                    color=SUBTEXT_COLOR,
                    text_align=ft.TextAlign.CENTER,
                ),
                ft.Container(width=620, content=suggestion_cards),
            ],
        ),
    )

    loading_row = ft.Container(
        visible=False,
        padding=ft.Padding.symmetric(horizontal=14, vertical=8),
        margin=ft.Margin.symmetric(horizontal=14, vertical=4),
        border_radius=14,
        bgcolor=AI_CARD_BG,
        border=ft.Border.all(1, BORDER_COLOR),
        content=ft.Row(
            tight=True,
            spacing=10,
            controls=[
                ft.ProgressRing(width=16, height=16, stroke_width=2.2, color=ACCENT_CYAN),
                ft.Text("Thinking...", size=13, color=TEXT_COLOR),
            ],
        ),
    )

    # ------------------------------------------------------------------ #
    # Message Bubble Builder
    # ------------------------------------------------------------------ #
    def build_message_control(
        sender: str,
        text: str,
        cards: list[dict] | None = None,
    ) -> tuple[ft.Control, ft.Markdown | None, ft.Column]:
        is_user = sender.lower() == "you"
        raw_holder = {"text": text}

        if is_user:
            edit_btn = ft.TextButton(
                "✎ Edit",
                style=ft.ButtonStyle(color=SUBTEXT_COLOR, padding=4),
                on_click=lambda _e: page.run_task(open_edit_dialog, raw_holder["text"]),
            )
            bubble = ft.Container(
                bgcolor=USER_BUBBLE_BG,
                border=ft.Border.all(1, "#384666"),
                border_radius=18,
                padding=ft.Padding.symmetric(horizontal=14, vertical=10),
                width=520 if (page.width or 900) >= 700 else None,
                content=ft.Column(
                    spacing=4,
                    tight=True,
                    controls=[
                        ft.Text(text, size=14, color=TEXT_COLOR, selectable=True),
                        ft.Row(alignment=ft.MainAxisAlignment.END, controls=[edit_btn]),
                    ],
                ),
            )
            row = ft.Row(alignment=ft.MainAxisAlignment.END, controls=[bubble])
            return row, None, ft.Column()

        md = ft.Markdown(
            value=text,
            selectable=True,
            extension_set=ft.MarkdownExtensionSet.GITHUB_WEB,
            on_tap_link=lambda e: page.run_task(open_url_async, e.data),
        )
        cards_col = ft.Column(spacing=6)
        _populate_cards(cards_col, cards)

        async def _on_copy(_e):
            await copy_text_async(raw_holder["text"])

        def _on_listen(_e):
            was_enabled = tts.enabled
            tts.enabled = True
            speak_async(raw_holder["text"])
            if not was_enabled:
                tts.enabled = False

        async def _on_regen(_e):
            last = state.get("last_prompt")
            if last and not state["busy"]:
                await submit_prompt(last[0], last[1], record_user=True)

        actions = ft.Row(
            spacing=6,
            controls=[
                ft.TextButton("Copy", on_click=_on_copy, style=ft.ButtonStyle(color=SUBTEXT_COLOR)),
                ft.TextButton("🔊 Listen", on_click=_on_listen, style=ft.ButtonStyle(color=SUBTEXT_COLOR)),
                ft.TextButton("↻ Regenerate", on_click=_on_regen, style=ft.ButtonStyle(color=SUBTEXT_COLOR)),
            ],
        )

        card = ft.Container(
            expand=True,
            bgcolor=AI_CARD_BG,
            border=ft.Border.all(1, BORDER_COLOR),
            border_radius=16,
            padding=ft.Padding.symmetric(horizontal=14, vertical=10),
            content=ft.Row(
                vertical_alignment=ft.CrossAxisAlignment.START,
                spacing=12,
                controls=[
                    ft.Container(
                        width=30,
                        height=30,
                        border_radius=15,
                        alignment=ft.Alignment.CENTER,
                        gradient=ft.LinearGradient(colors=[ACCENT_CYAN, ACCENT_INDIGO]),
                        content=ft.Text("✦", size=14, weight=ft.FontWeight.BOLD, color="#090d16"),
                    ),
                    ft.Column(
                        expand=True,
                        spacing=6,
                        controls=[
                            ft.Text(sender, size=12, weight=ft.FontWeight.BOLD, color=ACCENT_CYAN),
                            md,
                            cards_col,
                            actions,
                        ],
                    ),
                ],
            ),
        )
        card.data = raw_holder
        return card, md, cards_col

    def _populate_cards(col: ft.Column, cards: list[dict] | None) -> None:
        col.controls.clear()
        for c in cards or []:
            title = c.get("title", "")
            sub = c.get("subtitle", "")
            url = c.get("url", "")
            col.controls.append(
                ft.Container(
                    bgcolor=SURFACE_BG,
                    border=ft.Border.all(1, BORDER_COLOR),
                    border_radius=10,
                    padding=ft.Padding.symmetric(horizontal=12, vertical=8),
                    ink=True,
                    on_click=(lambda _e, u=url: page.run_task(open_url_async, u)) if url else None,
                    content=ft.Column(
                        spacing=2,
                        controls=[
                            ft.Text(f"↗  {title}", size=12.5, weight=ft.FontWeight.W_600, color=TEXT_COLOR),
                            ft.Text(sub, size=11, color=SUBTEXT_COLOR) if sub else ft.Container(),
                        ],
                    ),
                )
            )

    def sync_hero_visibility() -> None:
        has_msgs = len(chat_list.controls) > 0
        welcome_hero.visible = not has_msgs
        chat_list.visible = has_msgs

    def render_history() -> None:
        chat_list.controls.clear()
        for turn in context.history:
            sender = "You" if turn.sender == "user" else settings.assistant_name
            ctrl, _, _ = build_message_control(sender, turn.text)
            chat_list.controls.append(ctrl)
        sync_hero_visibility()

    # ------------------------------------------------------------------ #
    # Sidebar & Mobile Drawer
    # ------------------------------------------------------------------ #
    sidebar_list = ft.ListView(expand=True, spacing=4)
    drawer_list = ft.ListView(expand=True, spacing=4)

    def refresh_chat_lists() -> None:
        convos = list_conversations()
        q = state["search_query"].strip().lower()
        for target_list, is_drawer in ((sidebar_list, False), (drawer_list, True)):
            target_list.controls.clear()
            for c in convos:
                if q and q not in c.title.lower():
                    continue
                is_active = c.id == context.conversation_id

                def _select(_e, cid=c.id, close_d=is_drawer):
                    context.switch_conversation(cid)
                    router.reset_for_new_conversation()
                    render_history()
                    refresh_chat_lists()
                    if close_d:
                        page.run_task(page.close_drawer)
                    page.update()

                def _rename(_e, cid=c.id, old_t=c.title):
                    open_rename_dialog(cid, old_t)

                def _delete(_e, cid=c.id):
                    delete_conversation(cid)
                    if cid == context.conversation_id:
                        next_id = get_or_create_latest_conversation()
                        context.switch_conversation(next_id)
                        router.reset_for_new_conversation()
                        render_history()
                    refresh_chat_lists()
                    page.update()

                target_list.controls.append(
                    ft.Container(
                        bgcolor=ELEVATED_BG if is_active else None,
                        border_radius=10,
                        padding=ft.Padding.symmetric(horizontal=10, vertical=6),
                        ink=True,
                        on_click=_select,
                        content=ft.Row(
                            spacing=4,
                            controls=[
                                ft.Text(
                                    c.title,
                                    expand=True,
                                    size=12.5,
                                    max_lines=1,
                                    overflow=ft.TextOverflow.ELLIPSIS,
                                    color=ACCENT_CYAN if is_active else TEXT_COLOR,
                                    weight=ft.FontWeight.W_600 if is_active else ft.FontWeight.NORMAL,
                                ),
                                ft.PopupMenuButton(
                                    icon=ft.Icons.MORE_HORIZ,
                                    icon_size=16,
                                    icon_color=SUBTEXT_COLOR,
                                    items=[
                                        ft.PopupMenuItem(content="Rename", on_click=_rename),
                                        ft.PopupMenuItem(content="Delete", on_click=_delete),
                                    ],
                                ),
                            ],
                        ),
                    )
                )

    def start_new_chat(_e=None) -> None:
        new_id = create_conversation()
        context.switch_conversation(new_id)
        router.reset_for_new_conversation()
        render_history()
        refresh_chat_lists()
        page.update()

    def on_search_change(e) -> None:
        state["search_query"] = e.control.value or ""
        refresh_chat_lists()
        page.update()

    def make_sidebar_body(in_drawer: bool = False) -> ft.Column:
        return ft.Column(
            expand=True,
            spacing=10,
            controls=[
                ft.Button(
                    "＋   New chat",
                    height=42,
                    width=float("inf"),
                    style=ft.ButtonStyle(
                        bgcolor=SURFACE_BG,
                        color=TEXT_COLOR,
                        shape=ft.RoundedRectangleBorder(radius=21),
                    ),
                    on_click=lambda _e: (
                        start_new_chat(),
                        page.run_task(page.close_drawer) if in_drawer else None,
                    ),
                ),
                ft.TextField(
                    hint_text="Search chats...",
                    value=state["search_query"],
                    height=38,
                    text_size=12.5,
                    bgcolor="#0a0e18",
                    border_color=BORDER_COLOR,
                    focused_border_color=ACCENT_INDIGO,
                    border_radius=10,
                    content_padding=ft.Padding.symmetric(horizontal=10, vertical=6),
                    on_change=on_search_change,
                ),
                ft.Text("RECENT CHATS", size=10, weight=ft.FontWeight.BOLD, color=SUBTEXT_COLOR),
                sidebar_list if not in_drawer else drawer_list,
                ft.Button(
                    "⚙  Settings & API Keys",
                    width=float("inf"),
                    style=ft.ButtonStyle(color=SUBTEXT_COLOR, bgcolor="transparent"),
                    on_click=lambda _e: open_settings_dialog(),
                ),
            ],
        )

    sidebar_panel = ft.Container(
        width=260,
        bgcolor=SIDEBAR_BG,
        border=ft.Border.only(right=ft.BorderSide(1, BORDER_COLOR)),
        padding=14,
        content=make_sidebar_body(in_drawer=False),
    )

    page.drawer = ft.NavigationDrawer(
        bgcolor="#0d111c",
        controls=[
            ft.Container(
                height=640,
                padding=14,
                content=make_sidebar_body(in_drawer=True),
            )
        ],
    )

    # ------------------------------------------------------------------ #
    # Header Controls (AI Switcher, Voice Persona, Mute, Settings)
    # ------------------------------------------------------------------ #
    provider_menu = ft.PopupMenuButton(
        tooltip="Switch AI Provider",
        content=ft.Container(
            padding=ft.Padding.symmetric(horizontal=11, vertical=6),
            border_radius=14,
            bgcolor=SURFACE_BG,
            border=ft.Border.all(1, BORDER_COLOR),
            content=ft.Text("✦ Gemini ▾", size=12, weight=ft.FontWeight.W_600, color=ACCENT_INDIGO),
        ),
    )

    def refresh_provider_badge() -> None:
        preset = PROVIDERS.get(settings.ai_provider)
        short = preset.label.replace("Google ", "") if preset else settings.ai_provider.title()
        model = settings.ai_model.strip() or "Default"
        if len(model) > 18:
            model = model[:16] + "…"
        provider_menu.content = ft.Container(
            padding=ft.Padding.symmetric(horizontal=11, vertical=6),
            border_radius=14,
            bgcolor=SURFACE_BG,
            border=ft.Border.all(1, BORDER_COLOR),
            content=ft.Text(f"✦ {short} · {model} ▾", size=12, weight=ft.FontWeight.W_600, color=ACCENT_INDIGO),
        )

        items = []
        for pid, p in PROVIDERS.items():
            mark = "✓ " if pid == settings.ai_provider else "   "
            src = get_api_key_source(pid)
            hint = "Key ready" if src != "none" else "Needs key"

            def _pick(_e, target_pid=pid):
                settings.ai_provider = target_pid
                settings.ai_model = ""
                save_settings(settings)
                refresh_provider_badge()
                if get_api_key_source(target_pid) == "none":
                    open_settings_dialog()
                page.update()

            items.append(ft.PopupMenuItem(content=f"{mark}{p.label} ({hint})", on_click=_pick))
        items.append(ft.PopupMenuItem(content="🔑 Manage API Keys & Models…", on_click=lambda _e: open_settings_dialog()))
        provider_menu.items = items

    voice_btn = ft.IconButton(
        icon=ft.Icons.VOLUME_UP if settings.voice_enabled else ft.Icons.VOLUME_OFF,
        icon_color=ACCENT_CYAN if settings.voice_enabled else SUBTEXT_COLOR,
        tooltip="Toggle voice / Mute immediately",
    )

    def toggle_voice(_e=None) -> None:
        settings.voice_enabled = not settings.voice_enabled
        tts.enabled = settings.voice_enabled
        if not settings.voice_enabled:
            stop_tts()
            set_status("READY", SUBTEXT_COLOR)
        voice_btn.icon = ft.Icons.VOLUME_UP if settings.voice_enabled else ft.Icons.VOLUME_OFF
        voice_btn.icon_color = ACCENT_CYAN if settings.voice_enabled else SUBTEXT_COLOR
        save_settings(settings)
        page.update()

    voice_btn.on_click = toggle_voice

    persona_menu = ft.PopupMenuButton(
        tooltip="Choose AI Voice Persona",
        content=ft.Container(
            padding=ft.Padding.symmetric(horizontal=10, vertical=6),
            border_radius=14,
            bgcolor=SURFACE_BG,
            border=ft.Border.all(1, BORDER_COLOR),
            content=ft.Text(
                f"🎙 {VOICE_PERSONAS.get(settings.voice_persona, VOICE_PERSONAS['lyra']).name}",
                size=12,
                color=TEXT_COLOR,
            ),
        ),
        items=[
            ft.PopupMenuItem(
                content=f"{p.name} — {p.tagline}",
                on_click=lambda _e, pid=p.id: select_persona(pid),
            )
            for p in VOICE_PERSONAS.values()
        ],
    )

    def select_persona(pid: str) -> None:
        settings.voice_persona = pid
        tts.persona = pid
        save_settings(settings)
        persona_menu.content = ft.Container(
            padding=ft.Padding.symmetric(horizontal=10, vertical=6),
            border_radius=14,
            bgcolor=SURFACE_BG,
            border=ft.Border.all(1, BORDER_COLOR),
            content=ft.Text(f"🎙 {VOICE_PERSONAS[pid].name}", size=12, color=TEXT_COLOR),
        )
        page.update()

    def toggle_sidebar_or_drawer(_e) -> None:
        if (page.width or 1000) < 820:
            page.run_task(page.show_drawer)
        else:
            state["sidebar_open"] = not state["sidebar_open"]
            sidebar_panel.visible = state["sidebar_open"]
            page.update()

    title_text = ft.Text(f"{settings.assistant_name} AI", size=17, weight=ft.FontWeight.BOLD, color=TEXT_COLOR)

    header = ft.Container(
        padding=ft.Padding.symmetric(horizontal=14, vertical=10),
        content=ft.Row(
            spacing=8,
            controls=[
                ft.IconButton(icon=ft.Icons.MENU, icon_color=TEXT_COLOR, on_click=toggle_sidebar_or_drawer),
                title_text,
                provider_menu,
                ft.Container(expand=True),
                status_pill,
                persona_menu,
                voice_btn,
                ft.IconButton(icon=ft.Icons.SETTINGS, icon_color=TEXT_COLOR, on_click=lambda _e: open_settings_dialog()),
            ],
        ),
    )

    # ------------------------------------------------------------------ #
    # Composer, Attachments, Streaming & Stop
    # ------------------------------------------------------------------ #
    attachments_row = ft.Row(wrap=True, spacing=6, visible=False)

    def refresh_attachments_ui() -> None:
        attachments_row.controls.clear()
        for path in state["attachments"]:
            name = Path(path).name

            def _remove(_e, p=path):
                if p in state["attachments"]:
                    state["attachments"].remove(p)
                refresh_attachments_ui()
                page.update()

            attachments_row.controls.append(
                ft.Container(
                    bgcolor=ELEVATED_BG,
                    border=ft.Border.all(1, BORDER_COLOR),
                    border_radius=12,
                    padding=ft.Padding.symmetric(horizontal=10, vertical=4),
                    ink=True,
                    on_click=_remove,
                    content=ft.Text(f"📎 {name}  ✕", size=11.5, color=ACCENT_CYAN),
                )
            )
        attachments_row.visible = bool(state["attachments"])

    async def pick_files_async(_e) -> None:
        files = await file_picker.pick_files(
            allow_multiple=True,
            dialog_title="Attach Images, PDFs, or Text/Code Files",
        )
        if not files:
            return
        for f in files:
            if f.path and f.path not in state["attachments"]:
                state["attachments"].append(f.path)
        refresh_attachments_ui()
        page.update()

    composer_input = ft.TextField(
        hint_text="Ask anything, attach images/PDFs, or set a timer...",
        multiline=True,
        min_lines=1,
        max_lines=4,
        shift_enter=True,
        expand=True,
        border=ft.InputBorder.NONE,
        text_size=14,
        color=TEXT_COLOR,
        content_padding=ft.Padding.symmetric(horizontal=8, vertical=8),
    )

    send_btn = ft.IconButton(
        icon=ft.Icons.ARROW_UPWARD,
        icon_color="#090d16",
        bgcolor=ACCENT_CYAN,
        tooltip="Send message (Enter)",
    )

    def set_busy_ui(busy: bool) -> None:
        state["busy"] = busy
        send_btn.icon = ft.Icons.STOP if busy else ft.Icons.ARROW_UPWARD
        send_btn.bgcolor = ERROR_COLOR if busy else ACCENT_CYAN
        send_btn.tooltip = "Stop generating" if busy else "Send message (Enter)"

    async def submit_prompt(
        text: str | None = None,
        attachments: list[str] | None = None,
        record_user: bool = True,
    ) -> None:
        if state["busy"]:
            if state["stop_event"] is not None:
                state["stop_event"].set()
            return

        if text is None:
            raw_text = (composer_input.value or "").strip()
            atts = list(state["attachments"])
            if not raw_text and not atts:
                return
            composer_input.value = ""
            state["attachments"].clear()
            refresh_attachments_ui()
        else:
            raw_text = text.strip()
            atts = list(attachments or [])
            if not raw_text and not atts:
                return

        state["last_prompt"] = (raw_text, atts)
        if record_user:
            display = raw_text
            if atts:
                names = ", ".join(Path(p).name for p in atts)
                display = f"{raw_text}\n[Attached: {names}]" if raw_text else f"[Attached: {names}]"
            user_ctrl, _, _ = build_message_control("You", display)
            chat_list.controls.append(user_ctrl)
            sync_hero_visibility()

        stop_event = threading.Event()
        state["stop_event"] = stop_event
        set_busy_ui(True)
        set_status("THINKING", "#fbbf24")
        loading_row.visible = True
        page.update()

        stream_card, stream_md, stream_cards_col = build_message_control(settings.assistant_name, "▌")
        stream_added = {"val": False}
        buf: list[str] = []
        loop = asyncio.get_running_loop()

        def on_chunk(chunk: str) -> None:
            buf.append(chunk)
            partial = "".join(buf)

            def _apply_ui():
                if not stream_added["val"]:
                    stream_added["val"] = True
                    loading_row.visible = False
                    chat_list.controls.append(stream_card)
                    sync_hero_visibility()
                if stream_md is not None:
                    stream_md.value = partial + " ▌"
                page.update()

            loop.call_soon_threadsafe(_apply_ui)

        def _worker() -> RouterResponse:
            return router.handle(
                raw_text,
                attachments=atts or None,
                on_chunk=on_chunk,
                stop_event=stop_event,
            )

        try:
            response = await asyncio.to_thread(_worker)
        except Exception as exc:
            response = RouterResponse(f"Something went wrong: {exc}")

        loading_row.visible = False
        set_busy_ui(False)
        state["stop_event"] = None

        if not stream_added["val"]:
            ai_ctrl, _, _ = build_message_control(settings.assistant_name, response.text, cards=response.cards)
            chat_list.controls.append(ai_ctrl)
        else:
            if stream_md is not None:
                stream_md.value = response.text
            stream_card.data["text"] = response.text
            _populate_cards(stream_cards_col, response.cards)

        sync_hero_visibility()
        refresh_chat_lists()
        set_status("READY", SUBTEXT_COLOR)
        page.update()

        if settings.voice_enabled:
            speak_async(response.text)

    composer_input.on_submit = lambda _e: page.run_task(submit_prompt)
    send_btn.on_click = lambda _e: page.run_task(submit_prompt)

    composer_pill = ft.Container(
        bgcolor=SURFACE_BG,
        border=ft.Border.all(1, BORDER_COLOR),
        border_radius=24,
        padding=ft.Padding.symmetric(horizontal=10, vertical=4),
        content=ft.Row(
            spacing=6,
            vertical_alignment=ft.CrossAxisAlignment.END,
            controls=[
                ft.IconButton(
                    icon=ft.Icons.ATTACH_FILE,
                    icon_color=ACCENT_CYAN,
                    tooltip="Attach files or images",
                    on_click=lambda _e: page.run_task(pick_files_async, _e),
                ),
                composer_input,
                send_btn,
            ],
        ),
    )

    # ------------------------------------------------------------------ #
    # Dialogs: Rename, Edit Prompt, Settings
    # ------------------------------------------------------------------ #
    def open_rename_dialog(cid: int, old_title: str) -> None:
        tf = ft.TextField(value=old_title, autofocus=True)

        def _save(_e):
            if (tf.value or "").strip():
                rename_conversation(cid, tf.value.strip())
                refresh_chat_lists()
            page.pop_dialog()
            page.update()

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text("Rename Chat"),
            content=tf,
            actions=[
                ft.TextButton("Cancel", on_click=lambda _e: (page.pop_dialog(), page.update())),
                ft.Button("Save", on_click=_save),
            ],
        )
        page.show_dialog(dlg)
        page.update()

    async def open_edit_dialog(old_text: str) -> None:
        tf = ft.TextField(value=old_text, multiline=True, min_lines=2, max_lines=5, autofocus=True)

        def _run(_e):
            val = (tf.value or "").strip()
            page.pop_dialog()
            page.update()
            if val:
                page.run_task(submit_prompt, val)

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text("Edit Prompt"),
            content=tf,
            actions=[
                ft.TextButton("Cancel", on_click=lambda _e: (page.pop_dialog(), page.update())),
                ft.Button("Send", on_click=_run),
            ],
        )
        page.show_dialog(dlg)
        page.update()

    def open_settings_dialog() -> None:
        provider_dd = ft.Dropdown(
            label="AI Provider",
            value=settings.ai_provider,
            options=[ft.DropdownOption(key=p.id, text=p.label) for p in PROVIDERS.values()],
        )
        model_dd = ft.Dropdown(
            label="Model (leave blank for default)",
            editable=True,
            enable_search=False,
            value=settings.ai_model,
            options=[ft.DropdownOption(key="", text="")]
            + [ft.DropdownOption(key=m, text=m) for m in PROVIDER_MODEL_SUGGESTIONS.get(settings.ai_provider, [])],
        )
        key_tf = ft.TextField(label="API Key", password=True, can_reveal_password=True, hint_text="Paste key here")
        key_status = ft.Text("", size=12)
        test_status = ft.Text("", size=12)

        def _refresh_key_status() -> None:
            pid = provider_dd.value or "gemini"
            preset = PROVIDERS[pid]
            src = get_api_key_source(pid)
            if src == "saved":
                key_status.value = f"Key saved for {preset.label}."
                key_status.color = OK_COLOR
            elif src == "environment":
                key_status.value = f"Using {preset.env_var} environment variable."
                key_status.color = OK_COLOR
            else:
                key_status.value = f"No key saved for {preset.label}. Get one at {preset.key_url}"
                key_status.color = SUBTEXT_COLOR

        def _on_provider_change(_e) -> None:
            pid = provider_dd.value or "gemini"
            model_dd.options = [ft.DropdownOption(key="", text="")] + [
                ft.DropdownOption(key=m, text=m) for m in PROVIDER_MODEL_SUGGESTIONS.get(pid, [])
            ]
            model_dd.value = ""
            _refresh_key_status()
            page.update()

        provider_dd.on_select = _on_provider_change
        _refresh_key_status()

        def _save_key(_e) -> None:
            pid = provider_dd.value or "gemini"
            try:
                set_api_key(pid, key_tf.value or "")
                key_tf.value = ""
                _refresh_key_status()
            except LLMError as exc:
                key_status.value = str(exc)
                key_status.color = ERROR_COLOR
            page.update()

        def _remove_key(_e) -> None:
            delete_api_key(provider_dd.value or "gemini")
            _refresh_key_status()
            page.update()

        async def _test_conn(_e) -> None:
            test_status.value = "Testing connection..."
            test_status.color = SUBTEXT_COLOR
            page.update()
            pid = provider_dd.value or "gemini"
            mod = (model_dd.value or "").strip()
            k_override = (key_tf.value or "").strip() or None

            def _probe() -> str:
                client = build_llm(pid, mod, settings.ai_temperature, api_key=k_override)
                return client.ask("Reply with the single word: ok")

            try:
                reply = await asyncio.to_thread(_probe)
                test_status.value = f"Connected: {reply[:50]}"
                test_status.color = OK_COLOR
            except LLMError as exc:
                test_status.value = str(exc)
                test_status.color = ERROR_COLOR
            page.update()

        name_tf = ft.TextField(label="Assistant Name", value=settings.assistant_name)
        voice_sw = ft.Switch(label="Speak replies aloud (Desktop Windows)", value=settings.voice_enabled)
        star_sw = ft.Switch(label="Live animated starfield background", value=settings.starfield_enabled)

        def _save_all(_e) -> None:
            settings.ai_provider = provider_dd.value or "gemini"
            settings.ai_model = (model_dd.value or "").strip()
            settings.assistant_name = (name_tf.value or "Jarvis").strip() or "Jarvis"
            settings.voice_enabled = bool(voice_sw.value)
            settings.starfield_enabled = bool(star_sw.value)
            save_settings(settings)

            tts.enabled = settings.voice_enabled
            if not settings.voice_enabled:
                stop_tts()
            starfield.set_enabled(settings.starfield_enabled)
            title_text.value = f"{settings.assistant_name} AI"
            page.title = title_text.value
            hero_title.value = f"Hello, I'm {settings.assistant_name}"
            voice_btn.icon = ft.Icons.VOLUME_UP if settings.voice_enabled else ft.Icons.VOLUME_OFF
            voice_btn.icon_color = ACCENT_CYAN if settings.voice_enabled else SUBTEXT_COLOR
            refresh_provider_badge()
            page.pop_dialog()
            page.update()

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text("Settings & AI Keys"),
            content=ft.Container(
                width=460,
                height=440,
                content=ft.Column(
                    scroll=ft.ScrollMode.AUTO,
                    spacing=10,
                    controls=[
                        provider_dd,
                        model_dd,
                        key_tf,
                        ft.Row(
                            spacing=8,
                            controls=[
                                ft.Button("Save Key", on_click=_save_key),
                                ft.TextButton("Remove Key", on_click=_remove_key),
                                ft.TextButton("Test Connection", on_click=lambda _e: page.run_task(_test_conn, _e)),
                            ],
                        ),
                        key_status,
                        test_status,
                        ft.Divider(color=BORDER_COLOR),
                        name_tf,
                        voice_sw,
                        star_sw,
                    ],
                ),
            ),
            actions=[
                ft.TextButton("Cancel", on_click=lambda _e: (page.pop_dialog(), page.update())),
                ft.Button("Save", on_click=_save_all),
            ],
        )
        page.show_dialog(dlg)
        page.update()

    # ------------------------------------------------------------------ #
    # Timer Trigger Callback & Responsive Resize
    # ------------------------------------------------------------------ #
    main_loop = asyncio.get_running_loop()

    def on_timer_fire(label: str) -> None:
        def _push():
            msg = f"⏰ Reminder: **{label}**"
            ai_ctrl, _, _ = build_message_control(settings.assistant_name, msg)
            chat_list.controls.append(ai_ctrl)
            sync_hero_visibility()
            notify(f"Timer finished: {label}")
            if settings.voice_enabled:
                speak_async(f"Reminder: {label}")
            page.update()

        main_loop.call_soon_threadsafe(_push)

    timers.set_callback(on_timer_fire)

    def on_resize(_e=None) -> None:
        wide = (page.width or 1000) >= 820
        sidebar_panel.visible = wide and state["sidebar_open"]
        persona_menu.visible = (page.width or 1000) >= 640
        status_pill.visible = (page.width or 1000) >= 560
        page.update()

    page.on_resize = on_resize

    # ------------------------------------------------------------------ #
    # Assemble Root Layout + Starfield Loop
    # ------------------------------------------------------------------ #
    refresh_provider_badge()
    refresh_chat_lists()
    render_history()

    main_column = ft.Column(
        expand=True,
        spacing=0,
        controls=[
            header,
            ft.Container(
                expand=True,
                alignment=ft.Alignment.TOP_CENTER,
                content=ft.Container(
                    width=880,
                    expand=True,
                    content=ft.Column(
                        expand=True,
                        controls=[welcome_hero, chat_list, loading_row],
                    ),
                ),
            ),
            ft.Container(
                padding=ft.Padding.symmetric(horizontal=14, vertical=10),
                alignment=ft.Alignment.CENTER,
                content=ft.Container(
                    width=840,
                    content=ft.Column(
                        spacing=6,
                        controls=[
                            attachments_row,
                            composer_pill,
                            ft.Text(
                                "Enter to send · Shift+Enter newline · Mobile & Laptop Ready",
                                size=11,
                                color=SUBTEXT_COLOR,
                                text_align=ft.TextAlign.CENTER,
                            ),
                        ],
                    ),
                ),
            ),
        ],
    )

    root = ft.Container(
        expand=True,
        gradient=ft.LinearGradient(
            begin=ft.Alignment(-1, -1),
            end=ft.Alignment(1, 1),
            colors=[BG_TOP, BG_MID, BG_BOTTOM],
        ),
        content=ft.Stack(
            expand=True,
            controls=[
                starfield.stack,
                ft.Row(expand=True, spacing=0, controls=[sidebar_panel, main_column]),
            ],
        ),
    )

    page.add(root)
    on_resize()

    async def animate_stars() -> None:
        step = 0.0
        while state["alive"]:
            await asyncio.sleep(0.9)
            if settings.starfield_enabled:
                step += 0.35
                starfield.tick(step)
                try:
                    page.update()
                except Exception:
                    break

    page.run_task(animate_stars)
