"""Open Interpreter wrapper for system tasks (file management, scripts, shell).

Open Interpreter is configured to use our local Ollama model. We allow
auto-execution for convenience, but route any task containing dangerous
keywords through an explicit confirmation gate.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import re
from contextlib import redirect_stdout, redirect_stderr
from datetime import datetime
from pathlib import Path
from typing import Optional

log = logging.getLogger(__name__)

HISTORY_PATH = Path(__file__).resolve().parent.parent / "data" / "task_history.json"

# Keywords that trigger confirmation prompts before execution.
DANGEROUS_PATTERNS = [
    r"\bdelete\b",
    r"\bdel\s+/[sf]",
    r"\bremove-item\b",
    r"\brm\s+-rf\b",
    r"\bformat\b",
    r"\bshutdown\b",
    r"\breboot\b",
    r"\bdrop\s+(table|database)\b",
    r"\bdiskpart\b",
]


class InterpreterTool:
    """Async wrapper around Open Interpreter with safety gating."""

    def __init__(
        self,
        ollama_model: str = "deepseek-r1:8b",
        ollama_base_url: str = "http://localhost:11434",
        auto_run: bool = True,
    ):
        self.ollama_model = ollama_model
        self.ollama_base_url = ollama_base_url
        self.auto_run = auto_run
        self._interpreter = None

    def _load(self):
        if self._interpreter is not None:
            return self._interpreter
        try:
            from interpreter import interpreter  # type: ignore
        except ImportError as exc:
            log.error("open-interpreter not installed: %s", exc)
            return None

        interpreter.auto_run = self.auto_run
        interpreter.llm.model = f"ollama/{self.ollama_model}"
        interpreter.llm.api_base = self.ollama_base_url
        interpreter.llm.context_window = 8192
        interpreter.llm.max_tokens = 2048
        interpreter.offline = True
        interpreter.safe_mode = "off"
        interpreter.system_message += (
            "\nYou are operating on a Windows machine. Prefer PowerShell when running shell commands."
        )
        self._interpreter = interpreter
        return interpreter

    def _is_dangerous(self, task: str) -> bool:
        text = task.lower()
        return any(re.search(p, text) for p in DANGEROUS_PATTERNS)

    async def run_system_task(self, task: str, force: bool = False) -> str:
        """Run a system task. Returns combined stdout/stderr/result string.

        If `force` is False and the task looks dangerous, returns a refusal asking
        for explicit confirmation.
        """
        if self._is_dangerous(task) and not force:
            return (
                "That task looks destructive, sir. Re-issue with `confirm: yes` "
                "to proceed (e.g., 'Yes, delete those files')."
            )

        result = await asyncio.to_thread(self._run_blocking, task)
        self._log_history(task, result, ok=not result.startswith("[ERROR]"))
        return result

    def _run_blocking(self, task: str) -> str:
        interp = self._load()
        if interp is None:
            return "[ERROR] Open Interpreter is not available."

        stdout = io.StringIO()
        stderr = io.StringIO()
        try:
            with redirect_stdout(stdout), redirect_stderr(stderr):
                response = interp.chat(task, display=False, stream=False)
        except Exception as exc:
            log.exception("Interpreter task failed")
            return f"[ERROR] {type(exc).__name__}: {exc}"

        pieces: list[str] = []
        if isinstance(response, list):
            for msg in response:
                if isinstance(msg, dict):
                    content = msg.get("content")
                    if isinstance(content, str) and content.strip():
                        pieces.append(content.strip())
        elif isinstance(response, str):
            pieces.append(response)

        captured_out = stdout.getvalue().strip()
        captured_err = stderr.getvalue().strip()
        if captured_out:
            pieces.append(f"[stdout]\n{captured_out}")
        if captured_err:
            pieces.append(f"[stderr]\n{captured_err}")

        return "\n\n".join(pieces) or "(no output)"

    @staticmethod
    def _log_history(task: str, result: str, ok: bool) -> None:
        try:
            HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
            data = json.loads(HISTORY_PATH.read_text(encoding="utf-8") or "[]") \
                if HISTORY_PATH.exists() else []
            data.append({
                "name": "system_task",
                "started_at": datetime.utcnow().isoformat(),
                "ok": ok,
                "task": task[:300],
                "result": (result or "")[:500],
            })
            data = data[-500:]
            HISTORY_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except Exception as exc:
            log.debug("History log failed: %s", exc)
