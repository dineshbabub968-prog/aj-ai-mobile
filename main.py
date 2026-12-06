"""
main.py

Cross-platform entry point for AJ AI (Desktop & Mobile/Web).

Run as Desktop app (Windows / macOS / Linux):
    python main.py

Run for Mobile & Any Browser over Wi-Fi (PWA-friendly):
    python main.py --web
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import flet as ft

from ui.flet_app import run_app


def main() -> None:
    parser = argparse.ArgumentParser(description="AJ AI Cross-Platform Assistant")
    parser.add_argument(
        "--web",
        action="store_true",
        help="Serve as a mobile-friendly web/PWA app on port 8550 (accessible over Wi-Fi).",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Serve web app without auto-opening a local browser tab (ideal for cloud/servers).",
    )
    parser.add_argument("--host", default="0.0.0.0", help="Host address in --web mode")
    parser.add_argument("--port", type=int, default=8550, help="Port in --web mode")
    args, _ = parser.parse_known_args()

    os.chdir(Path(__file__).resolve().parent)

    if args.headless:
        os.environ["FLET_FORCE_WEB_SERVER"] = "true"

    if args.web or args.headless:
        ft.run(
            run_app,
            name="AJ AI",
            host=args.host,
            port=args.port,
            view=ft.AppView.WEB_BROWSER,
        )
    else:
        ft.run(run_app, name="AJ AI")


if __name__ == "__main__":
    main()
