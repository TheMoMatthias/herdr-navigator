"""Which sessions reopen at logon: ticks, the rolling auto-tick, and per-session launch options.

A choice you make yourself (tick, untick, project on/off) is stored and always wins. Everything
else is decided fresh each time by the auto-tick: per project lane (the main checkout, and each
worktree on its own) the newest `per_lane` sessions you worked in during the last `window_days`.
Only explicit choices are stored, so the rule keeps rolling forward on its own.

State file: <state dir>/startup.json
  {"projects": {root: {"on": bool, "auto": bool}},
   "sessions": {"cli:id": {"tick": bool, "prefs": {...}}}}
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from dataclasses import dataclass, field

from . import jsonfile, projects, settings
from .sessions import Session

EFFORTS = ["", "low", "medium", "high", "xhigh", "max"]
PERMISSION_MODES = ["", "default", "acceptEdits", "auto", "plan", "dontAsk", "bypassPermissions"]
AGY_MODES = ["", "auto", "accept-edits", "plan", "bypassPermissions"]


def _path():
    return settings.state_dir() / "startup.json"


def load() -> dict:
    data = jsonfile.read(_path(), {})
    if not isinstance(data, dict):
        data = {}
    data.setdefault("projects", {})
    data.setdefault("sessions", {})
    return data


def save(data: dict) -> None:
    jsonfile.write(_path(), data, indent=1)


def skey(s: Session) -> str:
    return f"{s.cli}:{s.id}"


def lane(s: Session) -> str:
    return s.project.worktree or "main"


@dataclass
class Row:
    session: Session
    ticked: bool
    pinned: bool            # the tick is your choice (else the auto-tick decided)
    prefs: dict = field(default_factory=dict)


@dataclass
class ProjectRows:
    project: projects.Project
    on: bool                # restore this project at logon
    pinned: bool            # on/off is your choice
    auto: bool              # auto-tick runs in this project
    rows: list[Row] = field(default_factory=list)

    @property
    def ticked(self) -> list[Row]:
        return [r for r in self.rows if r.ticked] if self.on else []


def plan(sessions: list[Session], data: dict | None = None, now: float | None = None) -> list[ProjectRows]:
    """Every listed session grouped by project, with its tick decided. Newest project first."""
    data = data if data is not None else load()
    cfg = settings.load().restore
    now = now or time.time()
    per_lane = int(cfg.get("per_lane", 3))
    window = float(cfg.get("window_days", 3)) * 86400
    recency = float(cfg.get("recency_days", 14)) * 86400
    with_wt = bool(cfg.get("include_worktrees", True))
    from . import tidy  # one limit for both: what is closed when idle is not reopened at logon either
    on, idle_limit, _ = tidy.config()
    if on:
        window = min(window, idle_limit)
    groups: dict[str, ProjectRows] = {}
    for s in sorted(sessions, key=lambda s: -s.mtime):
        if s.subagent or (s.project.worktree and not with_wt):
            continue
        p = s.project
        g = groups.get(p.root)
        if not g:
            pd = data["projects"].get(p.root, {})
            pinned = "on" in pd
            on = pd["on"] if pinned else (now - s.mtime) <= recency
            base = projects.Project(p.root, p.name, "", p.path)
            g = groups[p.root] = ProjectRows(base, on, pinned, pd.get("auto", True))
        sd = data["sessions"].get(skey(s), {})
        g.rows.append(Row(s, False, "tick" in sd, sd.get("prefs", {})))
    for g in groups.values():
        budget: dict[str, int] = {}
        for r in g.rows:  # explicit ticks first: they use up their lane's budget
            if r.pinned:
                r.ticked = bool(data["sessions"][skey(r.session)]["tick"])
                if r.ticked:
                    budget[lane(r.session)] = budget.get(lane(r.session), 0) + 1
        for r in g.rows:  # newest first
            if r.pinned or not g.auto:
                continue
            ln = lane(r.session)
            fresh = now - r.session.mtime <= window or (on and tidy.protected(r.session.title))
            if fresh and budget.get(ln, 0) < per_lane:
                r.ticked = True
                budget[ln] = budget.get(ln, 0) + 1
    return sorted(groups.values(), key=lambda g: -max(r.session.mtime for r in g.rows))


def selected(sessions: list[Session], data: dict | None = None) -> list[Row]:
    """The sessions that reopen at logon, newest first, capped at max_sessions."""
    rows = [r for g in plan(sessions, data) for r in g.ticked]
    rows.sort(key=lambda r: -r.session.mtime)
    return rows[: int(settings.load().restore.get("max_sessions", 30))]


# ---- changing choices -------------------------------------------------------------------------

def set_tick(key: str, on: bool | None) -> None:
    """on=None hands the session back to the auto-tick."""
    data = load()
    sd = data["sessions"].setdefault(key, {})
    if on is None:
        sd.pop("tick", None)
    else:
        sd["tick"] = on
    if not sd:
        data["sessions"].pop(key, None)
    save(data)


def set_ticks(changes: dict[str, bool | None], projects_on: list[str] = ()) -> None:
    """Many ticks in one write. None hands a session back to the auto-tick."""
    data = load()
    for key, on in changes.items():
        sd = data["sessions"].setdefault(key, {})
        if on is None:
            sd.pop("tick", None)
        else:
            sd["tick"] = on
        if not sd:
            data["sessions"].pop(key, None)
    for root in projects_on:
        data["projects"].setdefault(root, {})["on"] = True
    save(data)


def reset_all() -> None:
    """Every tick and every project switch back to automatic; launch options stay."""
    data = load()
    data["projects"] = {}
    for key in list(data["sessions"]):
        data["sessions"][key].pop("tick", None)
        if not data["sessions"][key]:
            data["sessions"].pop(key)
    save(data)


# ---- how the lists look (collapsed projects); per machine, not part of the restore choice ----

def _ui_path() -> Path:
    return settings.state_dir() / "navigator-ui.json"


def ui_state() -> dict:
    data = jsonfile.read(_ui_path(), {})
    return data if isinstance(data, dict) else {}


def set_ui(key: str, value) -> None:
    data = ui_state()
    data[key] = value
    jsonfile.write(_ui_path(), data, indent=1)


def set_project(root: str, on: bool | None = None, auto: bool | None = None) -> None:
    data = load()
    pd = data["projects"].setdefault(root, {})
    if on is not None:
        pd["on"] = on
    if auto is not None:
        pd["auto"] = auto
    save(data)


def set_prefs(key: str, prefs: dict) -> None:
    data = load()
    sd = data["sessions"].setdefault(key, {})
    clean = {k: v for k, v in prefs.items() if v not in ("", None)}
    if clean:
        sd["prefs"] = clean
    else:
        sd.pop("prefs", None)
    if not sd:
        data["sessions"].pop(key, None)
    save(data)


def prefs_of(key: str) -> dict:
    return load()["sessions"].get(key, {}).get("prefs", {})


# ---- the command that relaunches a session ----------------------------------------------------

def _q(text: str) -> str:
    """Double-quoted argument that reads the same in PowerShell, cmd and POSIX shells."""
    safe = "".join(ch for ch in text if ch not in '"`$%!\\\r\n').strip()
    return f'"{safe or "session"}"'


def _options(cli: str, name: str, prefs: dict) -> str:
    """Name, Remote Control and launch options as flags (Claude / Antigravity), plus extra args (any CLI)."""
    out = ""
    if cli == "claude":
        r = settings.load().restore
        if name and r.get("claude_name", True):
            out += f" -n {_q(name)}"
        rc = prefs.get("remote_control", r.get("claude_remote_control", False))
        if rc:
            out += f" --remote-control {_q(name)}" if name else " --remote-control"
        if prefs.get("model"):
            out += f" --model {_q(prefs['model'])}"
        if prefs.get("effort") in EFFORTS[1:]:
            out += f" --effort {prefs['effort']}"
        if prefs.get("permission_mode") in PERMISSION_MODES[1:]:
            out += f" --permission-mode {prefs['permission_mode']}"
    elif cli == "agy":
        r = settings.load().restore
        if prefs.get("model"):
            out += f" --model {_q(prefs['model'])}"
        if prefs.get("effort") in EFFORTS[1:]:
            out += f" --effort {prefs['effort']}"
        mode = prefs.get("permission_mode", "")
        if mode == "bypassPermissions":
            out += " --dangerously-skip-permissions"
        elif mode in ("auto", "accept-edits", "plan"):
            out += f" --mode {mode}"
        if prefs.get("remote_control", r.get("agy_remote_control", False)) and "--no-server" in str(prefs.get("args", "")):
            out += " --remote-control"
        if prefs.get("sandbox"):
            out += " --sandbox"
    if prefs.get("args"):
        out += " " + str(prefs["args"]).strip()
    return out


def resolve_cli_exe(exe: str) -> str:
    """Find `exe` on PATH, or at its known per-user install location (e.g. agy installed after
    herdr started, before herdr's process PATH was refreshed)."""
    import os
    import shutil
    if shutil.which(exe):
        return exe
    if os.name == "nt" and exe.lower() in ("agy", "agy.exe"):
        cand = Path(os.environ.get("LOCALAPPDATA", "")) / "agy" / "bin" / "agy.exe"
        if cand.is_file():
            return str(cand)
    return ""


def ensure_agy_shared_server() -> bool:
    """Ensure the single machine-wide `agy` shared server + Remote Control daemon is running
    so all `agy --server` panes share one Web App instance instead of spawning duplicates."""
    import os
    import subprocess
    import time
    exe = resolve_cli_exe("agy")
    if not exe:
        return False
    nw = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    def _is_running() -> bool:
        try:
            st = subprocess.run([exe, "server", "status"], capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=5, creationflags=nw)
            return "Status: running" in (st.stdout or "")
        except (OSError, subprocess.SubprocessError):
            return False

    if _is_running():
        return True

    if os.name == "nt":
        # Keep the logon Run key registered so the single shared daemon starts automatically after reboot.
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Run",
                                0, winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, "AntigravityCliDaemon", 0, winreg.REG_SZ,
                                  f"{exe} remote-control serve")
        except OSError:
            pass
        # Launch `agy remote-control serve` with a hidden console (spawn.BACKGROUND) and
        # breakaway from any Job Object so it stays alive after the launcher/hook exits.
        from . import spawn as _spawn
        started = False
        for flags in (_spawn.BACKGROUND | _spawn.BREAKAWAY, _spawn.BACKGROUND):
            try:
                subprocess.Popen([exe, "remote-control", "serve"],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, close_fds=True,
                                 creationflags=flags)
                started = True
                break
            except OSError:
                continue
        if not started:
            return False
    else:
        try:
            subprocess.Popen([exe, "remote-control", "serve"],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError:
            return False

    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        time.sleep(0.3)
        if _is_running():
            return True
    return False


def agy_server_summary() -> tuple[bool, str]:
    """Return (running, short_status_text) for the single shared agy server + Remote Control daemon."""
    import subprocess
    exe = resolve_cli_exe("agy")
    if not exe:
        return False, "agy binary not found"
    nw = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        st = subprocess.run([exe, "server", "status"], capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=3, creationflags=nw)
        out = st.stdout or ""
        if "Status: running" in out:
            mode = "Remote Control" if "Mode: remote-control" in out else "local server"
            return True, f"● shared agy server running ({mode} — all sessions share one Web App)"
        return False, "○ shared agy server offline (auto-starts on launch)"
    except (OSError, subprocess.SubprocessError):
        return False, "○ shared agy server status unavailable"


def _resolve_tpl(cli: str, tpl: str) -> str:
    """If `cli` is agy and `agy` isn't on the running process's PATH yet, substitute its full exe path."""
    if cli == "agy" and tpl:
        import shutil
        head, _, rest = tpl.partition(" ")
        if head.lower() in ("agy", "agy.exe") and not shutil.which(head):
            resolved = resolve_cli_exe(head)
            if resolved:
                return f'& "{resolved}"' + (f" {rest}" if rest else "")
    return tpl


def launch_command(cli: str, sid: str, name: str = "", prefs: dict | None = None) -> str:
    """Resume command for one session, with its name and launch options."""
    # templates may use {name} too, so any CLI with a name flag can be taught it in settings
    tpl = _resolve_tpl(cli, settings.load().launch.get(f"{cli}_resume", ""))
    if not tpl:
        return ""
    return tpl.replace("{id}", sid).replace("{name}", _q(name or sid[:8])) + _options(cli, name, prefs or {})


def new_command(cli: str, name: str = "", prefs: dict | None = None) -> str:
    """Command that starts a new session of `cli`, named, with launch options."""
    tpl = _resolve_tpl(cli, settings.load().launch.get(f"{cli}_new", cli))
    return tpl.replace("{name}", _q(name or cli)) + _options(cli, name, prefs or {})


# ---- launch options for sessions that do not have an id yet -----------------------------------

def _pending_path():
    return settings.state_dir() / "pending-prefs.json"


def remember_for_pane(pane_id: str, prefs: dict) -> None:
    """A new session gets its id only once it runs: keep its options by pane until then."""
    clean = {k: v for k, v in prefs.items() if v not in ("", None)}
    if not clean:
        return
    try:
        data = json.loads(_pending_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data = {k: v for k, v in data.items() if time.time() - v.get("at", 0) < 3600}
    data[pane_id] = {"prefs": clean, "at": time.time()}
    jsonfile.write(_pending_path(), data)


def claim_pending(pane_id: str, key: str) -> None:
    """Called when a pane's session id appears: its pending options become the session's."""
    try:
        data = json.loads(_pending_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if pane_id in data:
        set_prefs(key, data.pop(pane_id)["prefs"])
        jsonfile.write(_pending_path(), data)


# ---- one-time import from the session-restore tool ----------------------------------------------

def import_session_restore(registry_path: str) -> str:
    """Carry over ticks, project switches and Claude launch options from session-restore's
    sessions-registry.json. Only explicit choices (pinned ticks, project on/off) come over:
    its auto-ticks are recomputed here by the same rule."""
    reg = json.loads(Path(registry_path).read_text(encoding="utf-8-sig"))
    data = load()
    n_s = n_p = 0
    for d in reg.get("directories", []):
        path = d.get("path", "")
        if not path:
            continue
        root = projects.resolve(path).root
        if d.get("shelved") or d.get("enabled") is False:
            data["projects"].setdefault(root, {})["on"] = False
            n_p += 1
        for s in d.get("sessions", []):
            sid = s.get("sessionId")
            if not sid or s.get("gone"):
                continue
            key = f"claude:{sid}"
            sd = data["sessions"].setdefault(key, {})
            if s.get("pinned"):
                sd["tick"] = bool(s.get("enabled"))
                n_s += 1
            p = s.get("prefs") or {}
            prefs = {"model": p.get("model"), "effort": p.get("effort"),
                     "permission_mode": p.get("permissionMode")}
            if p.get("remoteControl") is not None:
                prefs["remote_control"] = bool(p["remoteControl"])
            prefs = {k: v for k, v in prefs.items() if v not in ("", None)}
            if prefs:
                sd["prefs"] = prefs
            if not sd:
                data["sessions"].pop(key, None)
    save(data)
    return f"imported {n_s} ticks and {n_p} switched-off projects"


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 2 and sys.argv[1] == "import":
        print(import_session_restore(sys.argv[2]))
