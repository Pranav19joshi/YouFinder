"""Claude, through its own terminal program (claude -p) and the account that is signed in there."""

import asyncio
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from finder.llm.base import AnswerError, CallError, LLMError, T, with_retries

DEFAULT_MODEL = "sonnet"  # uses less of the plan's limit than opus
DEFAULT_EFFORT = "low"  # quick, and uses less of the limit; high thinks longer
TIMEOUT = 180  # seconds; leaves room for bigger jobs than search phrases
# Where winget puts it. A program started before the install doesn't have it in its PATH yet.
WINGET = "Microsoft/WinGet/Packages/Anthropic.ClaudeCode_*/claude.exe"
LIMIT_WORDS = ("usage limit", "hit your limit", "limit reached", "rate limit")


def find_claude() -> str | None:
    if found := shutil.which("claude"):
        return found
    local = os.environ.get("LOCALAPPDATA")
    return next((str(p) for p in Path(local).glob(WINGET)), None) if local else None


def clean_environment() -> dict[str, str]:
    """Without API keys, which would be billed separately, or the settings of a Claude session around us."""
    return {k: v for k, v in os.environ.items() if not k.upper().startswith(("CLAUDE", "ANTHROPIC"))}


class ClaudeProvider:
    name = "claude"
    batch = 20  # items labelled in one call

    def __init__(self, model: str | None = None) -> None:
        self._program = find_claude()
        if not self._program:
            raise LLMError("Claude Code isn't installed. Run: winget install Anthropic.ClaudeCode, then sign in with: claude")
        self.model = model or os.environ.get("FINDER_CLAUDE_MODEL") or DEFAULT_MODEL
        self.effort = os.environ.get("FINDER_CLAUDE_EFFORT") or DEFAULT_EFFORT
        self.tokens = 0

    async def run(self, prompt: str, text: str, schema: type[T]) -> T:
        answer = await with_retries("Claude", lambda: asyncio.to_thread(self._send, prompt, text, schema))
        return schema.model_validate_json(answer)

    def _send(self, prompt: str, text: str, schema: type[T]) -> str:
        command = [
            self._program, "-p", "--model", self.model, "--effort", self.effort, "--output-format", "json",
            "--system-prompt", prompt, "--json-schema", json.dumps(schema.model_json_schema()),
            # Only answers: no tools, connectors, skills, personal settings or saved chats.
            "--tools", "", "--strict-mcp-config", "--setting-sources", "", "--disable-slash-commands",
            "--no-session-persistence",
        ]  # fmt: skip
        with tempfile.TemporaryDirectory() as empty:  # so it can't pick up a project's files
            try:
                done = subprocess.run(
                    command, input=text, capture_output=True, encoding="utf-8", errors="replace", timeout=TIMEOUT,
                    cwd=empty, env=clean_environment(), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )  # fmt: skip
            except subprocess.TimeoutExpired as e:
                raise CallError("no answer in time") from e
            except OSError as e:
                raise LLMError(f"Claude Code couldn't start: {e}") from e
        try:
            reply = json.loads(done.stdout)
        except ValueError:
            reply = None
        if not isinstance(reply, dict):
            self._fail(done.stderr or done.stdout or f"exit code {done.returncode}")
        used = reply.get("usage") or {}
        self.tokens += sum(
            used.get(k) or 0
            for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
        )
        if reply.get("subtype") == "error_max_structured_output_retries":
            raise AnswerError("the answer didn't fit the JSON schema")
        if reply.get("is_error") or done.returncode:
            self._fail(str(reply.get("result") or reply.get("subtype")), reply.get("api_error_status"))
        answer = reply.get("structured_output")
        return json.dumps(answer) if answer is not None else reply.get("result") or ""

    @staticmethod
    def _fail(message: str, status: int | None = None) -> None:
        message = message.strip()[:500]
        if any(words in message.lower() for words in LIMIT_WORDS):
            raise LLMError(f"Claude's plan limit is used up for now: {message}")
        if "/login" in message.lower() or "not logged in" in message.lower():
            raise LLMError("Claude Code isn't signed in. Run: claude")
        raise CallError(message, status if isinstance(status, int) else 400)
