"""Local LLM through Ollama (no API key). Used by the Layer 1 researcher.

Ollama's /api/chat accepts a JSON schema in `format` and constrains the output to it.
"""
from __future__ import annotations

import json
import os

import requests

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
DEFAULT_MODEL = os.environ.get("RSI_OLLAMA_MODEL", "qwen3:4b-instruct")


def ask_json(system: str, user: str, schema: dict, model: str | None = None, timeout: int = 300) -> dict | None:
    """Returns the parsed JSON object, or None if the model or server failed."""
    try:
        r = requests.post(f"{OLLAMA_URL}/api/chat", timeout=timeout, json={
            "model": model or DEFAULT_MODEL,
            "stream": False,
            "think": False,  # thinking mode is ~3x slower on CPU; the schema keeps answers focused
            "format": schema,
            "options": {"temperature": 0.7},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        })
        r.raise_for_status()
        return json.loads(r.json()["message"]["content"])
    except (requests.RequestException, KeyError, json.JSONDecodeError):
        return None


def available() -> dict:
    try:
        tags = requests.get(f"{OLLAMA_URL}/api/tags", timeout=3).json()
        return {"ok": True, "models": [m["name"] for m in tags.get("models", [])]}
    except requests.RequestException:
        return {"ok": False, "models": []}
