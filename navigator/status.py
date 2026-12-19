"""One status line for herdr's tab bar (`[ui] tab_bar_right` command entry).

Leads with the key that opens the Navigator, then where you are, what needs you, and the key
that gets you there. Stdlib only and no transcript reads: it runs every few seconds.
"""
from __future__ import annotations

import json
import sys
import time
from collections import Counter

from . import herdr, insight, live, projects
from .model import STATE_ICON


STATE_WORD = {"blocked": "waiting", "done": "done", "working": "working", "idle": "idle", "inactive": "inactive"}


def _plain(counts: Counter) -> str:
    """'1 working, 2 idle' — words, not glyphs, so the bar reads without a legend."""
    return ", ".join(f"{counts[s]} {w}" for s, w in STATE_WORD.items() if counts.get(s)) or "no agents"


def _format_model(cli: str, model: str) -> str:
    """Human-readable provider/model label for the status bar across all CLIs."""
    m = (model or "").strip()
    low = m.lower()
    if low.startswith("gemini-"):
        parts = m.split("-")
        tiers = {"low", "medium", "high", "xhigh", "max"}
        if len(parts) >= 4 and parts[-1].lower() in tiers:
            core = " ".join(p.capitalize() if not p[0].isdigit() else p for p in parts[:-1])
            return f"{core} ({parts[-1].capitalize()})"
        return " ".join(p.capitalize() if not p[0].isdigit() else p for p in parts)
    if low.startswith("claude-"):
        parts = [p for p in m.split("-") if not (len(p) == 8 and p.isdigit())]
        if len(parts) >= 4 and parts[-1].isdigit() and parts[-2].isdigit():
            return f"Claude {parts[1].capitalize()} {parts[2]}.{parts[3]}"
        return " ".join(p.capitalize() if not p[0].isdigit() else p for p in parts)
    if m:
        return m
    return {
        "agy": "Gemini", "gemini": "Gemini", "claude": "Claude", "codex": "Codex",
        "opencode": "OpenCode", "kilo": "Kilo", "pi": "Pi", "omp": "OMP",
        "qwen": "Qwen", "copilot": "Copilot", "droid": "Droid", "cursor": "Cursor",
        "cline": "Cline", "hermes": "Hermes",
    }.get(cli, cli.capitalize() if cli else "Agent")


def _short_win(n: int) -> str:
    return f"{n / 1_048_576:.1f}M" if n >= 1_000_000 else f"{round(n / 1000)}K"


def _focused_context(snap: dict) -> str:
    """Model + context gauge for the focused agent pane, similar to Claude Code's status bar."""
    fp = snap.get("focused_pane_id", "")
    if not fp:
        return ""
    agent = next((a for a in snap.get("agents", []) if a.get("pane_id") == fp), None)
    if not agent:
        return ""
    cli = agent.get("agent", "")
    ref = agent.get("agent_session") or {}
    sid = str(ref.get("value") or "")
    path = str(ref.get("path") or "")
    if not path and cli == "claude" and sid:
        path = live._transcript_of(sid)
    elif not path and cli == "codex" and sid:
        path = insight.codex_rollout(sid)
    if not path:
        from . import model, sessions
        all_s = sessions.load_sessions(include_hidden=True)
        by_id = {(s.cli, s.id): s for s in all_s}
        if not sid:
            tab_lbl = next((t.get("label", "") for t in snap.get("tabs", []) if t.get("tab_id") == agent.get("tab_id")), "")
            sid = model._match_pane_session(agent, tab_lbl, all_s, set())
        if sid and (cli, sid) in by_id:
            path = by_id[(cli, sid)].path
    ctx = insight.context(cli, path, sid) if path else None
    today_str = ""
    if sid and cli in ("claude", "codex", "agy", "gemini"):
        try:
            from datetime import date
            from . import usage
            su = usage.collect().get((cli, sid))
            if su:
                td = su.period(date.today().isoformat())
                if td.fresh + td.out > 0:
                    today_str = f" · today {usage.human(td.fresh + td.out)}"
        except Exception:
            pass
    if not ctx:
        label = _format_model(cli, "")
        return f"{label}{today_str}" if today_str else ""
    label = _format_model(cli, ctx.model)
    compact_str = ""
    if cli == "agy":
        try:
            from . import settings as _settings
            lim = int(_settings.load().compact.get("auto_compact_tokens", 0) or 0)
            if 0 < lim < ctx.window:
                compact_str = f" · compact @{_short_win(lim)}"
        except Exception:
            pass
    if ctx.window:
        return f"{label} {ctx.bar()} {ctx.pct}% ({ctx.short}/{_short_win(ctx.window)}{compact_str}){today_str}"
    return f"{label} {ctx.short}{today_str}"


def line() -> str:
    """Most urgent first, then where you are, then the keys; every item says what it is and
    which key acts on it."""
    menu = "F1 Navigator · F5 Menu"
    try:
        snap = herdr.snapshot()
    except Exception:
        return f"herdr unreachable  │  {menu}"
    try:  # phone alert for an agent that has waited on you too long (off unless configured)
        from . import alerts
        alerts.check_waiting(snap)
    except Exception:
        pass
    ws_id = snap.get("focused_workspace_id", "")
    cwd = next((p.get("cwd", "") for p in snap.get("panes", []) if p.get("workspace_id") == ws_id), "")
    here = projects.resolve(cwd).label if cwd else "?"
    agents = snap.get("agents", [])
    mine = Counter(a.get("agent_status") for a in agents if a.get("workspace_id") == ws_id)
    elsewhere = [a for a in agents if a.get("workspace_id") != ws_id and a.get("agent_status") in ("blocked", "done")]
    labels = {w["workspace_id"]: w.get("label", "") for w in snap.get("workspaces", [])}
    parts = []
    blocked = [a for a in elsewhere if a.get("agent_status") == "blocked"]
    if blocked:
        names = sorted({labels.get(a.get("workspace_id"), "?") for a in blocked})
        parts.append(f"{STATE_ICON['blocked']} {', '.join(names)[:28]} waiting for you (Ctrl+Alt+I)")
    elif elsewhere:
        n = len(elsewhere)
        parts.append(f"{STATE_ICON['done']} {n} agent{'s' * (n != 1)} finished elsewhere (Ctrl+Alt+I)")
    parts.append(f"{here}: {_plain(mine)}")
    if fc := _focused_context(snap):
        parts.append(fc)
    in_herdr = {(a.get("agent_session") or {}).get("value") for a in agents}
    outside = [r for r in live._claude_registry(time.time()) if r.session_id not in in_herdr]
    _maybe_reconcile(outside)
    _maybe_resync_names(snap)
    if outside:
        n = len(outside)
        parts.append(f"{n} session{'s' * (n != 1)} outside herdr (F3)")
    parts.append(menu)
    return "  │  ".join(parts)


def _maybe_resync_names(snap) -> None:
    """A session renamed inside the CLI (/rename) changes its terminal title at once, but the
    labels the Navigator reports to herdr only follow on the next agent event: resync now."""
    from . import settings, sync
    stale = sorted((p["pane_id"], p["terminal_title_stripped"]) for p in snap.get("panes", [])
                   if p.get("agent") == "claude" and p.get("terminal_title_stripped")
                   and (p.get("tokens") or {}).get("session") not in (None, p["terminal_title_stripped"]))
    if not stale:
        return
    f = settings.state_dir() / "rename-sig.json"
    sig = json.dumps(stale)  # once per new title, so a lasting difference never loops
    try:
        if f.read_text(encoding="utf-8") == sig:
            return
    except OSError:
        pass
    f.write_text(sig, encoding="utf-8")
    sync.spawn_background()


def _maybe_reconcile(outside) -> None:
    """Sessions started or ended in other windows: refresh their mirror panes, in the background."""
    from . import mirrors, settings
    try:
        sel = (settings.state_dir() / "sidebar.json").stat().st_mtime
    except OSError:
        sel = 0
    sig = json.dumps([sorted(r.session_id for r in outside), sel, sorted(mirrors.load())])
    f = settings.state_dir() / "status-sig.json"
    try:
        if f.read_text(encoding="utf-8") == sig:
            return
    except OSError:
        pass
    f.write_text(sig, encoding="utf-8")
    if mirrors.enabled():
        mirrors.spawn_background()


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    try:  # this slow path only runs without a daemon: start one first, as herdr kills us after 4 s
        from . import daemon
        daemon.start()
    except Exception:
        pass
    print(line())
    _maybe_view()


def _maybe_view() -> None:
    """The tab bar runs this every few seconds even when no agent changes state: re-apply the
    Agents view herdr dropped (plugin reload, server restart) within ~20 s, for ~5 ms a check."""
    from . import settings, sync
    f = settings.state_dir() / "view-checked"
    try:
        if time.time() - f.stat().st_mtime < 20:
            return
    except OSError:
        pass
    try:
        f.touch()
    except OSError:
        pass
    sync.ensure_view()


if __name__ == "__main__":
    main()
