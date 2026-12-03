"""Run and watch your project's processes (a backend, a frontend…) and log files.

No UI here: threads read each process's output into a ring buffer, and the
Run tab polls the buffers. Everything a thread touches is append-only or a
plain attribute, so no locks are needed for the UI to read it.
"""

from __future__ import annotations

import atexit
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from rich.text import Text

from . import config

MAX_LINES = 5000
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07|\x1b[()][0-9A-B]")
_ERROR = re.compile(
    r"\b(?:ERROR|ERR!|FATAL|CRITICAL|PANIC|Traceback|Unhandled|EADDRINUSE)\b|\b\w*(?:Error|Exception)\b|\berror\b(?!s? *[:=]? *0)"
    r"|\bfailed\b",
)
_WARN = re.compile(r"\b(?:WARN|WARNING|warn|warning|Warning|DEPRECATED|deprecated|DeprecationWarning)\b")
_URL = re.compile(r"https?://(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1?\]|[\w.-]+\.local)(?::\d{2,5})?[^\s'\"<>)\]]*")


@dataclass
class LogLine:
    seq: int
    when: float
    raw: str  # with colour codes
    plain: str
    level: str  # "error", "warn" or ""
    source: str  # service name


@dataclass
class ServiceSpec:
    name: str
    command: str = ""
    cwd: str = "."  # relative to the repository root
    log_file: str = ""

    def to_json(self) -> dict:
        return {"name": self.name, "command": self.command, "cwd": self.cwd, "log_file": self.log_file}

    @classmethod
    def from_json(cls, data: dict) -> "ServiceSpec":
        return cls(
            str(data.get("name", "service")),
            str(data.get("command", "")),
            str(data.get("cwd", ".") or "."),
            str(data.get("log_file", "")),
        )


@dataclass
class Service:
    spec: ServiceSpec
    root: Path
    lines: deque = field(default_factory=lambda: deque(maxlen=MAX_LINES))
    total: int = 0  # lines ever received; with ``lines`` this tells a reader what is new
    status: str = "stopped"  # stopped, running, exited, crashed, stopping
    exit_code: int | None = None
    started: float = 0.0
    stopped_at: float = 0.0
    restarts: int = 0
    errors: int = 0
    warnings: int = 0
    url: str = ""
    pid: int | None = None
    _proc: subprocess.Popen | None = None
    _tail_stop: threading.Event | None = None
    _stopping: bool = False

    @property
    def name(self) -> str:
        return self.spec.name

    @property
    def running(self) -> bool:
        return self.status in ("running", "stopping") or bool(self._tail_stop and not self._tail_stop.is_set())

    @property
    def uptime(self) -> float:
        if not self.started:
            return 0.0
        end = self.stopped_at if self.status not in ("running", "stopping") else time.time()
        return max(0.0, end - self.started)

    # --------------------------------------------------------------- lines

    def _add(self, raw: str) -> None:
        raw = raw.rstrip("\r\n")
        if "\r" in raw:  # progress bars redraw with \r: keep what was drawn last
            raw = raw.rsplit("\r", 1)[-1] or raw.replace("\r", "")
        plain = _ANSI.sub("", raw)
        if not plain.strip():
            return
        level = "error" if _ERROR.search(plain) else "warn" if _WARN.search(plain) else ""
        if level == "error":
            self.errors += 1
        elif level == "warn":
            self.warnings += 1
        if not self.url and (match := _URL.search(plain)):
            self.url = match.group(0).replace("0.0.0.0", "localhost").rstrip(".,;")
        self.total += 1
        self.lines.append(LogLine(self.total, time.time(), raw, plain, level, self.name))

    def note(self, message: str) -> None:
        """A line from mogit itself (started, exited…), shown in the log."""
        self.total += 1
        self.lines.append(LogLine(self.total, time.time(), "", message, "mogit", self.name))

    def clear(self) -> None:
        self.lines.clear()
        self.errors = self.warnings = 0

    # ------------------------------------------------------- start / stop

    def start(self) -> None:
        if self.running:
            return
        self._stopping = False
        self.exit_code = None
        self.errors = self.warnings = 0
        self.url = ""
        cwd = (self.root / self.spec.cwd).resolve()
        if self.spec.log_file:
            self._start_tail((cwd / self.spec.log_file).resolve())
        if not self.spec.command:
            self.status = "running"
            self.started = time.time()
            return
        if not cwd.is_dir():
            self.status = "crashed"
            self.note(f"folder not found: {cwd}")
            return
        env = os.environ.copy()
        env.update({"FORCE_COLOR": "1", "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8", "CLICOLOR_FORCE": "1"})
        kwargs: dict = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        try:
            proc = subprocess.Popen(
                self.spec.command,
                shell=True,
                cwd=cwd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                **kwargs,
            )
        except OSError as error:
            self.status = "crashed"
            self.note(f"could not start: {error}")
            return
        self._proc, self.pid = proc, proc.pid
        self.status, self.started, self.stopped_at = "running", time.time(), 0.0
        self.note(f"▶ started · {self.spec.command}  (pid {proc.pid}, in {self.spec.cwd})")
        threading.Thread(target=self._read, args=(proc,), daemon=True).start()

    def _read(self, proc: subprocess.Popen) -> None:
        assert proc.stdout is not None
        for chunk in iter(proc.stdout.readline, b""):
            self._add(chunk.decode("utf-8", "replace"))
        code = proc.wait()
        if proc is not self._proc:
            return
        self.exit_code = code
        self.stopped_at = time.time()
        self.pid = None
        if self._stopping:
            self.status = "stopped"
            self.note("■ stopped")
        else:
            self.status = "exited" if code == 0 else "crashed"
            self.note(f"■ exited with code {code}")

    def _start_tail(self, path: Path) -> None:
        stop = threading.Event()
        self._tail_stop = stop

        def tail() -> None:
            position = -1
            self.note(f"▶ following {path}")
            while not stop.is_set():
                try:
                    size = path.stat().st_size
                except OSError:
                    stop.wait(1.0)
                    continue
                if position < 0:
                    position = max(0, size - 64_000)  # start with the end of the file
                if size < position:  # truncated or rotated
                    position = 0
                if size > position:
                    with path.open("rb") as handle:
                        handle.seek(position)
                        data = handle.read(size - position)
                    cut = data.rfind(b"\n") + 1
                    if cut:
                        for raw in data[:cut].splitlines():
                            self._add(raw.decode("utf-8", "replace"))
                        position += cut
                stop.wait(0.4)

        threading.Thread(target=tail, daemon=True).start()

    def stop(self) -> None:
        if self._tail_stop is not None:
            self._tail_stop.set()
        proc = self._proc
        if proc is None or proc.poll() is not None:
            if self.status in ("running", "stopping"):
                self.status = "stopped"
                self.stopped_at = time.time()
            return
        self._stopping = True
        self.status = "stopping"
        _kill_tree(proc)

    def restart(self) -> None:
        proc = self._proc
        self.stop()
        if proc is not None:
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                pass
        self.restarts += 1
        self.start()


def _kill_tree(proc: subprocess.Popen) -> None:
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        return
    try:
        group = os.getpgid(proc.pid)
        os.killpg(group, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return

    def finish() -> None:
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(group, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass

    threading.Thread(target=finish, daemon=True).start()


class ServiceGroup:
    """The services of one repository (or worktree)."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.services = [Service(spec, root) for spec in load_specs(root)]

    def find(self, name: str) -> Service | None:
        return next((s for s in self.services if s.name == name), None)

    def add(self, spec: ServiceSpec) -> Service:
        service = Service(spec, self.root)
        self.services.append(service)
        self.save()
        return service

    def update(self, service: Service, spec: ServiceSpec) -> None:
        service.spec = spec
        self.save()

    def remove(self, service: Service) -> None:
        service.stop()
        self.services.remove(service)
        self.save()

    def save(self) -> None:
        save_specs(self.root, [s.spec for s in self.services])

    @property
    def running(self) -> list[Service]:
        return [s for s in self.services if s.running]


class ServiceHub:
    """Every repository's services for this run of mogit; stopped when mogit exits."""

    def __init__(self) -> None:
        self.groups: dict[str, ServiceGroup] = {}
        atexit.register(self.stop_all)

    def group(self, root: Path) -> ServiceGroup:
        key = _key(root)
        if key not in self.groups:
            self.groups[key] = ServiceGroup(root)
        return self.groups[key]

    @property
    def running(self) -> list[Service]:
        return [s for g in self.groups.values() for s in g.running]

    def stop_all(self) -> None:
        for group in self.groups.values():
            for service in group.services:
                service.stop()


def _key(root: Path) -> str:
    return os.path.normcase(os.path.normpath(str(root)))


def load_specs(root: Path) -> list[ServiceSpec]:
    saved = config.load().get("services", {})
    if not isinstance(saved, dict):
        return []
    return [ServiceSpec.from_json(item) for item in saved.get(_key(root), []) if isinstance(item, dict)]


def save_specs(root: Path, specs: list[ServiceSpec]) -> None:
    saved = config.load().get("services", {})
    if not isinstance(saved, dict):
        saved = {}
    saved[_key(root)] = [spec.to_json() for spec in specs]
    config.save(services=saved)


# ----------------------------------------------------------------- detection

_FRONT_HINTS = ("vite", "next", "react-scripts", "@angular/cli", "nuxt", "svelte", "astro", "vue", "parcel", "webpack")
_SUBDIRS = ("frontend", "client", "web", "ui", "app", "site", "backend", "server", "api", "service")


def detect(root: Path) -> list[ServiceSpec]:
    """Commands that probably start this project's servers, best guesses first."""
    found: list[ServiceSpec] = []
    places = [root] + [root / name for name in _SUBDIRS if (root / name).is_dir()]
    try:
        places += sorted(
            child for child in root.iterdir()
            if child.is_dir() and child not in places and not child.name.startswith((".", "_"))
            and child.name not in ("node_modules", "venv", "dist", "build", "target")
            and ((child / "package.json").exists() or (child / "pyproject.toml").exists() or (child / "manage.py").exists())
        )
    except OSError:
        pass
    for place in places:
        rel = "." if place == root else place.relative_to(root).as_posix()
        name_base = root.name if place == root else place.name
        found += _detect_node(place, rel, name_base)
        found += _detect_python(place, rel, name_base)
        if (place / "go.mod").exists():
            found.append(ServiceSpec(name_base, "go run .", rel))
        if (place / "Cargo.toml").exists():
            found.append(ServiceSpec(name_base, "cargo run", rel))
    for compose in ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml"):
        if (root / compose).exists():
            found.append(ServiceSpec("containers", "docker compose up", "."))
            break
    procfile = root / "Procfile"
    if procfile.exists():
        for line in procfile.read_text(encoding="utf-8", errors="replace").splitlines():
            name, _, command = line.partition(":")
            if command.strip() and not name.startswith("#"):
                found.append(ServiceSpec(name.strip(), command.strip(), "."))
    unique: dict[tuple[str, str], ServiceSpec] = {}
    for spec in found:
        unique.setdefault((spec.command, spec.cwd), spec)
    return list(unique.values())


def _detect_node(place: Path, rel: str, name: str) -> list[ServiceSpec]:
    package = place / "package.json"
    if not package.exists():
        return []
    try:
        data = json.loads(package.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    scripts = data.get("scripts") or {}
    if not isinstance(scripts, dict):
        return []
    runner = "npm run"
    if (place / "pnpm-lock.yaml").exists():
        runner = "pnpm"
    elif (place / "yarn.lock").exists():
        runner = "yarn"
    elif (place / "bun.lockb").exists() or (place / "bun.lock").exists():
        runner = "bun run"
    deps = {**(data.get("dependencies") or {}), **(data.get("devDependencies") or {})}
    label = "frontend" if any(hint in deps for hint in _FRONT_HINTS) and rel == "." else name
    for script in ("dev", "start", "serve", "watch"):
        if script in scripts:
            return [ServiceSpec(label, f"{runner} {script}", rel)]
    return []


def _detect_python(place: Path, rel: str, name: str) -> list[ServiceSpec]:
    prefix = "uv run " if (place / "uv.lock").exists() else ""
    if (place / "manage.py").exists():
        return [ServiceSpec(name if rel != "." else "backend", f"{prefix}python manage.py runserver", rel)]
    for candidate in ("main.py", "app.py", "server.py", "api.py", "app/main.py", "src/main.py"):
        path = place / candidate
        if not path.exists():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")[:20000]
        except OSError:
            continue
        module = candidate[:-3].replace("/", ".")
        if "FastAPI(" in text:
            return [ServiceSpec(name if rel != "." else "backend", f"{prefix}uvicorn {module}:app --reload", rel)]
        if "Flask(" in text:
            return [ServiceSpec(name if rel != "." else "backend", f"{prefix}flask --app {module} run --debug", rel)]
    return []


def format_uptime(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m {seconds % 60:02d}s"
    return f"{seconds // 3600}h {seconds % 3600 // 60:02d}m"


def ansi_text(raw: str) -> Text:
    return Text.from_ansi(raw, no_wrap=True)
