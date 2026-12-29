"""Groq, through its OpenAI-style web API."""

import asyncio
import os
from typing import Any

import requests

from finder.llm.base import TIMEOUT, AnswerError, CallError, LLMError, T, with_retries

URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_MODEL = "openai/gpt-oss-120b"
MAX_OUTPUT_TOKENS = 4096  # includes the model's thinking; the free tier allows 8,000 tokens a minute


def strict_schema(node: Any) -> Any:
    """Strict mode wants every field required and no extra fields."""
    if isinstance(node, list):
        return [strict_schema(item) for item in node]
    if not isinstance(node, dict):
        return node
    out = {key: strict_schema(value) for key, value in node.items()}
    if isinstance(node.get("properties"), dict):
        out["required"] = list(node["properties"])
        out["additionalProperties"] = False
    return out


class GroqProvider:
    name = "groq"
    batch = 4  # items labelled in one call  # small, to fit the free tier's tokens a minute

    def __init__(self, api_key: str | None = None, model: str | None = None) -> None:
        self._key = api_key or os.environ.get("GROQ_API_KEY", "").strip()
        if not self._key:
            raise LLMError("GROQ_API_KEY is empty. Paste your key into the .env file.")
        self.model = model or os.environ.get("GROQ_MODEL") or DEFAULT_MODEL
        self.tokens = 0

    async def run(self, prompt: str, text: str, schema: type[T]) -> T:
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": prompt}, {"role": "user", "content": text}],
            "max_completion_tokens": MAX_OUTPUT_TOKENS,
            "reasoning_effort": "low",  # keeps token use down
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": schema.__name__,
                    "strict": True,
                    "schema": strict_schema(schema.model_json_schema()),
                },
            },
        }
        answer = await with_retries("Groq", lambda: asyncio.to_thread(self._send, body))
        return schema.model_validate_json(answer)

    def _send(self, body: dict[str, Any]) -> str:
        try:
            reply = requests.post(URL, json=body, headers={"Authorization": f"Bearer {self._key}"}, timeout=TIMEOUT)
        except requests.RequestException as e:
            raise CallError(str(e)) from e
        if not reply.ok:
            # Strict mode can still fail. That is a bad answer, so ask() should try again with the reason.
            if reply.status_code == 400 and "json_validate_failed" in reply.text:
                raise AnswerError(reply.json()["error"]["message"])
            try:
                wait = float(reply.headers.get("retry-after", ""))
            except ValueError:
                wait = None
            raise CallError(f"{reply.status_code}: {reply.text[:500]}", reply.status_code, wait)
        data = reply.json()
        self.tokens += (data.get("usage") or {}).get("total_tokens", 0)
        return data["choices"][0]["message"]["content"] or ""
