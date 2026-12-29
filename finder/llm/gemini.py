"""Google Gemini."""

import os

from google import genai
from google.genai import types

from finder.llm.base import TIMEOUT, CallError, LLMError, T, with_retries

DEFAULT_MODEL = "gemini-helium"


class GeminiProvider:
    name = "gemini"
    batch = 20  # items labelled in one call

    def __init__(self, api_key: str | None = None, model: str | None = None) -> None:
        key = api_key or os.environ.get("GEMINI_API_KEY", "").strip()
        if not key:
            raise LLMError("GEMINI_API_KEY is empty. Paste your key into the .env file.")
        self.model = model or os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL
        # The SDK retries silently by default, which would multiply with our own retries.
        options = types.HttpOptions(timeout=TIMEOUT * 1000, retry_options=types.HttpRetryOptions(attempts=1))
        self.tokens = 0
        self._client = genai.Client(api_key=key, http_options=options)

    async def run(self, prompt: str, text: str, schema: type[T]) -> T:
        answer = await with_retries("Gemini", lambda: self._send(prompt, text, schema))
        return schema.model_validate_json(answer)

    async def _send(self, prompt: str, text: str, schema: type[T]) -> str:
        try:
            interaction = await self._client.aio.interactions.create(
                model=self.model,
                system_instruction=prompt,
                input=text,
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": schema.model_json_schema(),
                },
                store=False,
            )
        # The SDK has several unrelated error classes, so go by the status code.
        except Exception as e:
            raise CallError(str(e), getattr(e, "status_code", None) or getattr(e, "code", None)) from e
        self.tokens += getattr(getattr(interaction, "usage", None), "total_tokens", None) or 0
        return interaction.output_text or ""
