"""Auto-discovers task plugins in this folder and wires them into the scheduler.

Each task file must expose:
    TASK_NAME       : str — unique identifier
    TASK_DESCRIPTION: str — short human-readable summary
    SCHEDULE        : dict — APScheduler trigger kwargs (must include 'trigger')
    async def run(context) -> str

Tasks can be enabled/disabled via data/task_config.json (auto-created).
New or modified files are picked up at runtime via watchdog.
"""

from __future__ import annotations

import importlib.util
import inspect
import json
import logging
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional

log = logging.getLogger(__name__)

TASKS_DIR = Path(__file__).resolve().parent
TASK_CONFIG_PATH = Path(__file__).resolve().parent.parent / "data" / "task_config.json"

SKIP_FILES = {"__init__.py", "task_loader.py"}


class TaskLoader:
    """Loads tasks from disk, registers them with the scheduler, and hot-reloads."""

    def __init__(self, context, scheduler):
        self.context = context
        self.scheduler = scheduler
        self._modules: dict[str, Any] = {}
        self._observer = None
        TASK_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        if not TASK_CONFIG_PATH.exists():
            TASK_CONFIG_PATH.write_text("{}", encoding="utf-8")

    # ------------------------------------------------------------------
    def load_all(self) -> None:
        """Scan tasks/ once at startup and register every valid task."""
        for path in sorted(TASKS_DIR.glob("*.py")):
            if path.name in SKIP_FILES:
                continue
            self._load_one(path)

    def _load_one(self, path: Path) -> Optional[str]:
        """Import a task module by file path. Returns the task name on success."""
        mod_name = f"jarvis_tasks_{path.stem}"
        spec = importlib.util.spec_from_file_location(mod_name, path)
        if spec is None or spec.loader is None:
            log.warning("Could not spec task module %s", path)
            return None
        module = importlib.util.module_from_spec(spec)
        try:
            sys.modules[mod_name] = module
            spec.loader.exec_module(module)
        except Exception as exc:
            log.error("Task %s failed to import: %s", path.name, exc)
            return None

        name = getattr(module, "TASK_NAME", None)
        desc = getattr(module, "TASK_DESCRIPTION", "")
        schedule = getattr(module, "SCHEDULE", None)
        run_fn = getattr(module, "run", None)

        if not name or not isinstance(name, str):
            log.warning("Task %s missing TASK_NAME; skipping.", path.name)
            return None
        if not callable(run_fn) or not inspect.iscoroutinefunction(run_fn):
            log.warning("Task %s missing async run() function; skipping.", name)
            return None
        if not isinstance(schedule, dict) or "trigger" not in schedule:
            log.warning("Task %s has invalid SCHEDULE; skipping.", name)
            return None

        self._modules[name] = module
        self.scheduler.register_task(
            name=name, description=desc, schedule=schedule, run_coro=run_fn
        )
        # Apply persisted enabled flag if present.
        cfg = self._read_config()
        if name in cfg and isinstance(cfg[name], dict) and "enabled" in cfg[name]:
            self.scheduler.set_enabled(name, bool(cfg[name]["enabled"]))
        return name

    # ------------------------------------------------------------------
    def get_task(self, name: str) -> Optional[Any]:
        """Return the imported task module by TASK_NAME, or None if unknown.

        The dashboard's Run Now endpoint uses this to invoke a task's run()
        coroutine directly, bypassing the scheduler so the call happens
        inside the request's own event loop.
        """
        return self._modules.get(name)

    def get_all_tasks(self) -> list[dict[str, Any]]:
        """Dashboard helper: status of every registered task."""
        return self.scheduler.get_job_status()

    def set_enabled(self, name: str, enabled: bool) -> bool:
        ok = self.scheduler.set_enabled(name, enabled)
        if ok:
            cfg = self._read_config()
            cfg.setdefault(name, {})["enabled"] = enabled
            TASK_CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        return ok

    def _read_config(self) -> dict[str, Any]:
        try:
            return json.loads(TASK_CONFIG_PATH.read_text(encoding="utf-8") or "{}")
        except Exception:
            return {}

    # ------------------------------------------------------------------
    # Hot reload via watchdog
    # ------------------------------------------------------------------
    def start_hot_reload(self) -> None:
        """Watch tasks/ for new or modified .py files and reload them on change."""
        try:
            from watchdog.events import FileSystemEventHandler  # type: ignore
            from watchdog.observers import Observer  # type: ignore
        except ImportError:
            log.warning("watchdog not installed; hot-reload disabled.")
            return

        loader = self

        class Handler(FileSystemEventHandler):
            def on_created(self, event):
                if event.is_directory:
                    return
                path = Path(event.src_path)
                if path.suffix == ".py" and path.name not in SKIP_FILES:
                    log.info("Detected new task file: %s", path.name)
                    # Small debounce to let editors finish writing.
                    threading.Timer(0.6, loader._load_one, args=[path]).start()

            def on_modified(self, event):
                if event.is_directory:
                    return
                path = Path(event.src_path)
                if path.suffix == ".py" and path.name not in SKIP_FILES:
                    log.info("Detected modified task file: %s", path.name)
                    threading.Timer(0.6, loader._load_one, args=[path]).start()

        self._observer = Observer()
        self._observer.schedule(Handler(), str(TASKS_DIR), recursive=False)
        self._observer.start()
        log.info("Task hot-reload watcher active on %s", TASKS_DIR)

    def stop_hot_reload(self) -> None:
        if self._observer is not None:
            try:
                self._observer.stop()
                self._observer.join(timeout=2)
            except Exception:
                pass
