"""
ai/llm.py

Cross-platform LLM client supporting Google Gemini (default: gemini-3.5-flash-lite),
Groq, and OpenAI with raw-UTF-8 SSE streaming, stop cancellation, and multimodal
image attachments.

API keys use OS keyring when available and fall back cleanly to an app-local
keys file / environment variables on mobile or sandboxed platforms.
"""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

import requests

from core.app_paths import get_keys_fallback_path

KEYRING_SERVICE = "AJ_AI_CrossPlatform"


class LLMError(Exception):
    """User-facing failure: no API key configured, network/API failure, etc."""


@dataclass(frozen=True)
class ProviderPreset:
    id: str
    label: str
    base_url: str
    default_model: str
    env_var: str
    key_url: str


PROVIDERS: dict[str, ProviderPreset] = {
    "gemini": ProviderPreset(
        id="gemini",
        label="Google Gemini",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        default_model="gemini-3.5-flash-lite",
        env_var="GEMINI_API_KEY",
        key_url="https://aistudio.google.com/apikey",
    ),
    "groq": ProviderPreset(
        id="groq",
        label="Groq",
        base_url="https://api.groq.com/openai/v1",
        default_model="openai/gpt-oss-120b",
        env_var="GROQ_API_KEY",
        key_url="https://console.groq.com/keys",
    ),
    "openai": ProviderPreset(
        id="openai",
        label="OpenAI",
        base_url="https://api.openai.com/v1",
        default_model="gpt-4o-mini",
        env_var="OPENAI_API_KEY",
        key_url="https://platform.openai.com/api-keys",
    ),
}

PROVIDER_MODEL_SUGGESTIONS: dict[str, list[str]] = {
    "gemini": [
        "gemini-3.5-flash-lite",
        "gemini-3.5-flash",
        "gemini-3.8-flash",
        "gemini-flash-latest",
        "gemini-pro-latest",
    ],
    "groq": ["openai/gpt-oss-120b", "llama-3.3-70b-versatile", "llama-3.1-8b-instant"],
    "openai": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini"],
}


class BaseLLM(ABC):
    @abstractmethod
    def ask(
        self,
        prompt: str,
        system: str | None = None,
        images: list[str] | None = None,
    ) -> str:
        """Send a prompt and return the reply text."""

    def ask_stream(
        self,
        prompt: str,
        system: str | None = None,
        images: list[str] | None = None,
        stop_event: threading.Event | None = None,
    ) -> Iterator[str]:
        yield self.ask(prompt, system=system, images=images)


def _encode_image_data_url(image_path: str) -> str:
    path = Path(image_path)
    mime, _ = mimetypes.guess_type(str(path))
    if not mime or not mime.startswith("image/"):
        mime = "image/png"
    raw = path.read_bytes()
    b64 = base64.b64encode(raw).decode("ascii")
    return f"data:{mime};base64,{b64}"


def _extract_error_detail(response) -> str:
    if response is None:
        return ""
    try:
        data = response.json()
        if isinstance(data, list) and data:
            data = data[0]
        if isinstance(data, dict):
            err = data.get("error")
            if isinstance(err, dict) and err.get("message"):
                return str(err["message"]).strip()[:140]
            if data.get("message"):
                return str(data["message"]).strip()[:140]
    except Exception:
        pass
    return ""


def _describe_http_error(status: int, label: str, detail: str = "") -> str:
    suffix = f" ({detail})" if detail else ""
    if status in (401, 403):
        return f"{label} rejected the API key. Check it in Settings."
    if status == 404:
        return f"{label} doesn't recognise that model. Check the model name in Settings.{suffix}"
    if status == 400:
        return f"{label} rejected the request. Check the API key or model name.{suffix}"
    if status == 429:
        return f"{label} is limiting requests right now. Try again in a moment."
    if status == 503:
        return f"{label} is temporarily busy right now. Try again in a moment or switch models."
    return "The AI service is currently unavailable."


class OpenAICompatibleLLM(BaseLLM):
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        temperature: float = 0.4,
        label: str = "The AI service",
    ):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.temperature = temperature
        self.label = label

    def _build_messages(
        self,
        prompt: str,
        system: str | None = None,
        images: list[str] | None = None,
    ) -> list[dict]:
        messages: list[dict] = []
        if system:
            messages.append({"role": "system", "content": system})

        valid_images = [p for p in (images or []) if Path(p).is_file()]
        if valid_images:
            parts: list[dict] = [{"type": "text", "text": prompt}]
            for img in valid_images:
                try:
                    parts.append({"type": "image_url", "image_url": {"url": _encode_image_data_url(img)}})
                except OSError:
                    continue
            messages.append({"role": "user", "content": parts})
        else:
            messages.append({"role": "user", "content": prompt})
        return messages

    def ask(
        self,
        prompt: str,
        system: str | None = None,
        images: list[str] | None = None,
    ) -> str:
        messages = self._build_messages(prompt, system=system, images=images)
        try:
            response = requests.post(
                f"{self.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={"model": self.model, "messages": messages, "temperature": self.temperature},
                timeout=30,
            )
            response.raise_for_status()
            response.encoding = "utf-8"
        except requests.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else 0
            raise LLMError(_describe_http_error(status, self.label, _extract_error_detail(exc.response))) from exc
        except requests.RequestException as exc:
            raise LLMError("The AI service is currently unavailable.") from exc

        try:
            return response.json()["choices"][0]["message"]["content"].strip()
        except (KeyError, IndexError, ValueError, TypeError, AttributeError) as exc:
            raise LLMError("The AI service returned an unexpected response.") from exc

    def ask_stream(
        self,
        prompt: str,
        system: str | None = None,
        images: list[str] | None = None,
        stop_event: threading.Event | None = None,
    ) -> Iterator[str]:
        messages = self._build_messages(prompt, system=system, images=images)
        try:
            response = requests.post(
                f"{self.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={
                    "model": self.model,
                    "messages": messages,
                    "temperature": self.temperature,
                    "stream": True,
                },
                stream=True,
                timeout=45,
            )
            response.raise_for_status()
            response.encoding = "utf-8"
        except requests.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else 0
            raise LLMError(_describe_http_error(status, self.label, _extract_error_detail(exc.response))) from exc
        except requests.RequestException as exc:
            raise LLMError("The AI service is currently unavailable.") from exc

        try:
            for raw_line in response.iter_lines(chunk_size=1, decode_unicode=False):
                if stop_event is not None and stop_event.is_set():
                    break
                if not raw_line:
                    continue
                line = raw_line.decode("utf-8", errors="replace").strip() if isinstance(raw_line, bytes) else str(raw_line).strip()
                if not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    payload = json.loads(data_str)
                except ValueError:
                    continue
                choices = payload.get("choices") or []
                if not choices:
                    continue
                content = (choices[0].get("delta") or {}).get("content")
                if content:
                    yield content
        finally:
            try:
                response.close()
            except Exception:
                pass


# ---------------------------------------------------------------------- #
# API key storage (keyring -> local app storage fallback -> env var)
# ---------------------------------------------------------------------- #
def _keyring():
    try:
        import keyring
        return keyring
    except Exception:
        return None


def _read_local_keys() -> dict[str, str]:
    path = get_keys_fallback_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_local_keys(data: dict[str, str]) -> None:
    path = get_keys_fallback_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def get_api_key(provider_id: str) -> str | None:
    preset = PROVIDERS.get(provider_id)
    if preset is None:
        return None

    kr = _keyring()
    if kr is not None:
        for service in (KEYRING_SERVICE, "AJ_AI"):
            try:
                saved = kr.get_password(service, provider_id)
                if saved:
                    return saved
            except Exception:
                pass

    local = _read_local_keys().get(provider_id)
    if local:
        return local

    return os.environ.get(preset.env_var) or None


def get_api_key_source(provider_id: str) -> str:
    preset = PROVIDERS.get(provider_id)
    if preset is None:
        return "none"

    kr = _keyring()
    if kr is not None:
        for service in (KEYRING_SERVICE, "AJ_AI"):
            try:
                if kr.get_password(service, provider_id):
                    return "saved"
            except Exception:
                pass

    if _read_local_keys().get(provider_id):
        return "saved"
    return "environment" if os.environ.get(preset.env_var) else "none"


def set_api_key(provider_id: str, key: str) -> None:
    key = key.strip()
    if provider_id not in PROVIDERS:
        raise LLMError("Unknown AI provider.")
    if not key:
        raise LLMError("Paste an API key first.")

    kr = _keyring()
    if kr is not None:
        try:
            kr.set_password(KEYRING_SERVICE, provider_id, key)
            return
        except Exception:
            pass

    data = _read_local_keys()
    data[provider_id] = key
    _write_local_keys(data)


def delete_api_key(provider_id: str) -> None:
    kr = _keyring()
    if kr is not None:
        for service in (KEYRING_SERVICE, "AJ_AI"):
            try:
                kr.delete_password(service, provider_id)
            except Exception:
                pass
    data = _read_local_keys()
    if provider_id in data:
        del data[provider_id]
        _write_local_keys(data)


def build_llm(
    provider_id: str,
    model: str = "",
    temperature: float = 0.4,
    api_key: str | None = None,
) -> BaseLLM:
    preset = PROVIDERS.get(provider_id)
    if preset is None:
        raise LLMError("Unknown AI provider. Pick one in Settings.")

    key = (api_key or "").strip() or get_api_key(provider_id)
    if not key:
        raise LLMError(f"No API key is set for {preset.label}. Add one in Settings.")

    return OpenAICompatibleLLM(
        base_url=preset.base_url,
        api_key=key,
        model=(model or "").strip() or preset.default_model,
        temperature=temperature,
        label=preset.label,
    )


def get_llm(settings) -> BaseLLM:
    return build_llm(settings.ai_provider, settings.ai_model, settings.ai_temperature)
