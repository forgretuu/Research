"""Classify why a sentence cites a reference, using a local ollama model."""
from __future__ import annotations

import json
import os

import httpx

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")

PURPOSES = ["背景", "手法・結果の利用", "比較", "拡張・改良", "批判・限界指摘", "データ・ツール"]

PROMPT = """You classify the purpose of a citation in an academic paper.
Sentence (the citation in question is marked with ⟦ ⟧):
{sentence}

Choose exactly one label:
- 背景: general background, motivation, or related-work mention
- 手法・結果の利用: the citing paper uses a method, theorem, definition or result from the cited work
- 比較: compares against the cited work (baseline, similarity, difference)
- 拡張・改良: extends, generalizes or improves the cited work
- 批判・限界指摘: points out a limitation, error, or weakness of the cited work
- データ・ツール: uses a dataset, software, library, or benchmark from the cited work

Answer as JSON: {{"label": "<one label>", "reason": "<short reason in Japanese, under 40 chars>"}}"""


def models() -> list[str]:
    try:
        r = httpx.get(f"{OLLAMA_URL}/api/tags", timeout=3)
        return [m["name"] for m in r.json().get("models", [])]
    except (httpx.HTTPError, ValueError):
        return []


def classify(sentence: str, a: int, z: int, model: str) -> tuple[str, str]:
    marked = sentence[:a] + "⟦" + sentence[a:z] + "⟧" + sentence[z:]
    r = httpx.post(
        f"{OLLAMA_URL}/api/generate",
        json={
            "model": model,
            "prompt": PROMPT.format(sentence=marked),
            "format": "json",
            "stream": False,
            "options": {"temperature": 0},
            "keep_alive": "10m",
        },
        timeout=180,
    )
    r.raise_for_status()
    data = json.loads(r.json()["response"])
    label = str(data.get("label", "")).strip()
    if label not in PURPOSES:
        label = next((p for p in PURPOSES if p in label or label in p and label), "背景")
    return label, str(data.get("reason", ""))[:80]
