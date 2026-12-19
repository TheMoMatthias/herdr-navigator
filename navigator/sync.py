"""Startup/event hook: keep herdr's own UI project-aware.

* auto-named workspaces are renamed to their project (never a name you typed yourself);
* linked-worktree workspaces are named after the session(s) working in them;
* every workspace reports `$agents` (e.g. "!1 ✓1", plus a pulsing ● while one works) and `$s1`..`$s8`: one line per session working
  in it (tabs included, sessions in other windows marked ↗), which the sidebar shows indented under
  the Space, so a session in a second tab is never hidden behind its workspace's name;
* every agent pane reports `$session` (its name as the CLI shows it), `$project`
  (project ⎇ worktree) and `$subagents` for the sidebar Agent rows.
Only changed values are sent, so frequent status events stay cheap. Idempotent.
"""
from __future__ import annotations

import itertools
import json
import os
from pathlib import Path
import time
from collections import Counter

from . import herdr, model, settings, spawn

SOURCE = f"plugin:{settings.PLUGIN_ID}"


_SEQ = (str(n) for n in itertools.count(int(time.time() * 1000) * 1000))
RESEND_SECONDS = 300  # a periodic full resend heals any lost report (the daemon's heal pass, too)


def _load_sent() -> dict:
    try:
        d = json.loads((settings.state_dir() / "sync-sent.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d.get("sent", {}) if time.time() - d.get("at", 0) < RESEND_SECONDS else {}


def _save_sent(sent: dict, started: float, forced: bool) -> None:
    f = settings.state_dir() / "sync-sent.json"
    try:
        at = started if forced else json.loads(f.read_text(encoding="utf-8")).get("at", started)
    except (OSError, ValueError):
        at = started
    try:
        f.write_text(json.dumps({"at": at, "sent": sent}), encoding="utf-8")
    except OSError:
        pass


def _report(kind: str, target: str, name: str, value: str, old: dict, sent: dict, seq: str) -> None:
    """Queue one token; _flush sends every changed token of a target in a single call."""
    k = f"{kind}:{target}:{name}"
    if old.get(k) == value:
        sent[k] = value
        return
    _PENDING.setdefault((kind, target), []).append((k, name, value))


_PENDING: dict[tuple[str, str], list[tuple[str, str, str]]] = {}


MAX_TOKENS = 16  # herdr: "a metadata report may update at most 16 tokens"


def _flush(sent: dict) -> None:
    batches = [(kind, target, all_items[i:i + MAX_TOKENS]) for (kind, target), all_items in _PENDING.items()
               for i in range(0, len(all_items), MAX_TOKENS)]
    for kind, target, items in batches:
        try:  # the socket: one in-process call per target (the CLI costs a process each)
            herdr.report_metadata(kind, target, SOURCE, {name: (value or None) for _, name, value in items},
                                  int(next(_SEQ)))
        except (herdr.HerdrError, OSError, ValueError):
            args = []
            for _, name, value in items:
                args += ["--token", f"{name}={value}"] if value else ["--clear-token", name]
            try:
                herdr.run(kind, "report-metadata", target, "--source", SOURCE, *args, "--seq", next(_SEQ))
            except (herdr.HerdrError, OSError):
                continue
        for k, _, value in items:
            sent[k] = value  # only confirmed reports are remembered, so a failure is retried
    _PENDING.clear()


SESSION_ROWS = 8
SIDE_ICON = {"blocked": "!", "reply": "?", "done": "●", "working": "◐", "idle": "○", "inactive": "◌",
             "unknown": "○"}
PAD = "\u2800"  # braille blank: herdr strips ASCII whitespace and Word Joiner, but preserves \u2800


# The Space heading's tally: only the states that want a look; idle and inactive sessions are
# left out (the rows below still list them) and working ones show as the pulsing dot instead.
TALLY_ICON = {"blocked": "!", "reply": "?", "done": "✓"}

# A project with a session working gets a pulsing dot at the end of its heading row (Spaces:
# $pulse, Agents: $spulse). herdr cannot animate a token, so the daemon steps through PULSE_FRAMES
# (pulse_tick): the frame rides along as trailing zero-width marks that setup.PULSE_TOKEN's rules
# shade from bright to dim. Zero-width, so every frame is one column: blanks that grew and shrank
# shifted the whole row's right side to and fro. A sync only ever reports the first frame (or "").
PULSE = "●"
PULSE_MARK = "⁤"  # invisible plus: zero-width, and used by no other token
PULSE_SHADES = 6  # bright, then five steps dimmer: down and back up is one breath (10 frames)
PULSE_FRAMES = [PULSE + PULSE_MARK * k for k in (*range(PULSE_SHADES), *range(PULSE_SHADES - 2, 0, -1))]
PULSE_TOKENS = ("spulse",)  # a working session's row in the Agents panel
# A working project's heading glows instead of carrying a dot: GLOW_FLAG on its text marks it, and the
# daemon appends one GLOW character per frame (zero-width; setup.GRP_TOKEN shades the accent by it).
GLOW_FLAG = "⁣"
GLOW = ("", "‌", "‍", "⁠")
GLOW_SEQ = (0, 0, 1, 2, 3, 3, 2, 1, 0, 0)  # one breath, as long as PULSE_FRAMES


def pulse_mark(agents: list) -> str:
    return PULSE if any(a.status == "working" for a in agents) else ""


_PULSE = {"mtime": 0.0, "targets": [], "glows": {}, "frame": 0}


def pulse_tick() -> None:
    """Advance every pulsing dot one frame (the daemon calls this every PULSE_EVERY). The dots
    are the pulse tokens the last sync left set, read from its sent-cache when that changes."""
    f = settings.state_dir() / "sync-sent.json"
    try:
        m = f.stat().st_mtime
    except OSError:
        return
    if m != _PULSE["mtime"]:
        _PULSE["mtime"] = m
        sent = _load_sent()

        def key(k):
            return (k.split(":", 1)[0], *k.split(":", 1)[1].rsplit(":", 1))  # pane ids hold ":" (w6:pF)
        targets = [key(k) for k, v in sent.items() if v and k.rsplit(":", 1)[-1] in PULSE_TOKENS]
        glows = {key(k): v for k, v in sent.items() if k.rsplit(":", 1)[-1] == "grp" and GLOW_FLAG in (v or "")}
        for kind, target, name in set(_PULSE["targets"]) - set(targets):
            _send_pulse(kind, target, name, None)  # stopped: never leave a frame of ours behind
        for t in set(_PULSE["glows"]) - set(glows):  # stopped glowing: put back what the sync last sent
            _send_pulse(*t, sent.get(":".join(t)) or None)
        _PULSE["targets"], _PULSE["glows"] = targets, glows
    if not _PULSE["targets"] and not _PULSE["glows"]:
        return
    _PULSE["frame"] = (_PULSE["frame"] + 1) % len(PULSE_FRAMES)
    for kind, target, name in _PULSE["targets"]:
        _send_pulse(kind, target, name, PULSE_FRAMES[_PULSE["frame"]])
    glow = GLOW[GLOW_SEQ[_PULSE["frame"] % len(GLOW_SEQ)]]
    for (kind, target, name), text in _PULSE["glows"].items():
        _send_pulse(kind, target, name, text + glow)


def pulsing() -> bool:
    return bool(_PULSE["targets"] or _PULSE["glows"])


def _send_pulse(kind: str, target: str, name: str, value: str | None) -> None:
    try:
        herdr.report_metadata(kind, target, SOURCE, {name: value}, int(next(_SEQ)))
    except (herdr.HerdrError, OSError, ValueError):
        pass


def side_counts(agents: list) -> str:
    c = Counter(a.status for a in agents)
    return " ".join(f"{icon}{c[s]}" for s, icon in TALLY_ICON.items() if c.get(s))


# Context in use: a 4-cell bar (▰▰▱▱) of the window after every session, in its own token so
# herdr colours it (setup.CTX_TOKEN): green, yellow from 200K, red from 700K. herdr colours by
# the text, so the level rides along as zero-width spaces the rules match: they take no cell,
# so every bar has the same width (braille blanks did, and pushed a yellow bar's row apart).
ZW = "\u200b"
CTX_LEVEL = {"ok": "", "warn": ZW, "full": ZW * 2}


def ctx_mark(a) -> str:
    """Context bar with invisible level markers; empty 4-cell bar when unknown so columns stay aligned."""
    c = getattr(a, "context", None)
    return c.bar() + CTX_LEVEL[c.level] if c else "▱▱▱▱"


work_count = model.work_count


def room(chrome: int, floor: int) -> int:
    """Characters a name may use in the sidebar: its live width (uiwidth.live, which follows a
    mouse drag) less the `chrome` the row spends on tree lines, icons and marks. Never below
    `floor`, the old fixed limit, so a narrow sidebar clips exactly as before."""
    try:
        from . import uiwidth
        return max(floor, uiwidth.live() - chrome)
    except Exception:
        return floor


def work_mark(a) -> str:
    """Compact breakdown of background work: sub-agents (a), shell jobs (j), workflows (w)."""
    subs = len(getattr(a, "subagents", ()) or ())
    jobs = int(getattr(a, "jobs", 0) or 0)
    wfs = int(getattr(a, "workflows", 0) or 0)
    parts = []
    if subs:
        parts.append(f"{subs}a")
    if jobs:
        parts.append(f"{jobs}j")
    if wfs:
        parts.append(f"{wfs}w")
    return ("↳" + " ".join(parts)) if parts else ""


def session_lines(label: str, agents: list, folded: bool = False) -> list[str]:
    return [r[0] for r in session_rows(label, agents, folded)]


PROVIDER_LABEL = {
    "claude": "[C]",
    "agy": "[G]",
    "gemini": "[G]",
    "codex": "[X]",
    "pi": "[P]",
    "opencode": "[O]",
    "kilo": "[K]",
    "qwen": "[Q]",
    "copilot": "[CP]",
    "droid": "[D]",
    "amp": "[A]",
    "cline": "[CL]",
    "cursor": "[CU]",
    "cursor-agent": "[CU]",
    "hermes": "[H]",
}


def sidebar_name(a) -> str:
    """Session name shown in herdr's sidebar, prefixed with a compact ASCII provider tag ([G], [C], ...)."""
    name = a.display
    cli = getattr(a, "cli", "")
    tag = PROVIDER_LABEL.get(cli, f"[{cli[0].upper()}]" if cli else "")
    if tag and not name.startswith(tag):
        return f"{tag} {name}"
    return name


def space_summary(agents: list) -> str:
    """Rich compact Space summary: urgent/active counts + provider split + peak context warning."""
    if not agents:
        return ""
    counts = Counter(a.status for a in agents)
    parts = []
    if n := counts["blocked"] + counts["reply"]:
        parts.append(f"!{n}")
    if n := counts["working"]:
        parts.append(f"◐{n}")
    if n := counts["done"]:
        parts.append(f"✓{n}")
    provs = Counter("G" if a.cli in ("agy", "gemini") else ("C" if a.cli == "claude" else a.cli[:1].upper()) for a in agents)
    prov_str = " ".join(f"{provs[k]}{k}" for k in ("G", "C") if provs.get(k))
    other = sum(v for k, v in provs.items() if k not in ("G", "C"))
    if other:
        prov_str = (prov_str + f" {other}+").strip()
    high_ctx = any(getattr(getattr(a, "context", None), "level", "") == "full" for a in agents)
    segs = [s for s in (" ".join(parts), prov_str, "ctx!" if high_ctx else "") if s]
    return " · ".join(segs)


def space_alerts(agents: list) -> list[str]:
    """Alert-only sub-lines for compact_spaces: shown ONLY when an agent is blocked or asking a question."""
    waiting = [a for a in agents if a.question or a.status in ("blocked", "reply")]
    if not waiting:
        return []
    out = []
    for i, a in enumerate(waiting[:2]):
        prefix = "└─ " if i == min(len(waiting), 2) - 1 else "├─ "
        q = a.question.text[:24] if a.question and a.question.text else "waiting"
        out.append(f"{prefix}! {sidebar_name(a)[:22]}: {q}")
    return out


def space_work(agents: list) -> str:
    """Total background jobs + sub-agents across a Space (↳N)."""
    n = sum(work_count(a) for a in agents)
    return f"↳{n}" if n else ""


def session_rows(label: str, agents: list, folded: bool = False) -> list[tuple[str, str]]:
    """(line, ↳ mark) per session: the indented lines a Space shows under itself: one per session, urgent first. A worktree
    Space already named after its only session shows none (it would just repeat the name). A
    folded project keeps only the sessions that need you, plus a "+N folded" line."""
    agents = sorted(agents, key=lambda a: (model.rank(a), a.display.lower()))
    if len(agents) == 1 and agents[0].display.strip().lower() == label.strip().lower():
        return []
    hidden = [a for a in agents if a.status not in model.NEEDS_YOU] if folded else []
    lines = [(f"{'↗' if not a.in_herdr else SIDE_ICON.get(a.status, '○')} {sidebar_name(a)[:room(16, 30)]}", work_mark(a))
             for a in agents if a not in hidden]
    if hidden:
        lines.append((f"+{len(hidden)} folded", ""))
    if len(lines) > SESSION_ROWS:
        lines = lines[:SESSION_ROWS - 1] + [(f"+{len(lines) - SESSION_ROWS + 1} more", "")]
    return [(("└─ " if i == len(lines) - 1 else "├─ ") + t, w) for i, (t, w) in enumerate(lines)]


# Status bands inside a project in herdr's Agents panel: its sessions nest under one sub-heading
# per band, so what runs, what waits for you and what is idle read apart without the colours.
# done: finished while you were away; herdr turns it idle once you visit the session.
BANDS = {"working": "working", "blocked": "needs you", "reply": "needs you", "done": "done"}
# A session row's text is one colour for every state; the state is a small mark at the row's end
# (setup.MARK_TOKEN): ! needs you (orange), ✓ done (green), and a working session gets the same
# pulsing dot as its project heading ($spulse). Idle shows nothing.
STATE_MARK = {"needs you": "!", "done": "✓"}
STABLE_MARK = {
    "blocked": "! blocked",
    "reply": "! reply",
    "done": "✓ done",
    "working": "working",
    "idle": "idle",
    "inactive": "inactive",
}


def state_mark(a) -> str:
    if settings.load().agent_sort != "urgent":
        return STABLE_MARK.get(getattr(a, "status", ""), "")
    return STATE_MARK.get(band(a), "")


def row_pulse(a) -> str:
    return PULSE if band(a) == "working" else ""


def band(a) -> str:
    return BANDS.get(getattr(a, "status", ""), "idle")


def agent_tree(agents: list, folded: dict | None = None) -> list[tuple]:
    """herdr's Agents panel as a tree: (agent, order, heading, line, band, hidden, tally) per agent
    in herdr; the heading carrier also gets the tally (side_counts, "+N folded"). Projects come in
    the order of their most urgent agent, agents by model.rank (running, then needs you, then idle;
    the most recent state change first). The first shown agent of a project carries the project
    heading row. Its agents sit under a status label per band (working, needs you, done,
    idle; inactive counts as idle), "working 3", carried by the band's first agent, each band
    an indented list in one colour (state glyph, name, ↳N), padded so the bars line up; the state
    is also a mark at the row's end (state_mark, row_pulse). A
    folded project shows only the agents that need you (or its first agent, to carry the heading)."""
    folded = folded or {}
    mode = settings.load().agent_sort
    agents = [a for a in agents if a.in_herdr]
    first: dict[str, tuple] = {}
    for a in agents:
        if mode == "urgent":
            first[a.project.root] = min(first.get(a.project.root, (99,)), model.rank(a))
        else:
            urg = 0 if a.status in ("blocked", "reply") else 1
            first[a.project.root] = min(first.get(a.project.root, (99,)), (urg,))
    agents.sort(key=lambda a: (first[a.project.root], a.project.name.lower(), model.rank(a), a.display.lower()))
    out = []
    # every name padded to the longest shown one so the context bars and state marks form exact
    # vertical columns; background work (↳N) rides in its own $subagents token to the right.
    cap = room(22, 28) if mode == "urgent" else room(34, 26)
    width = max((len(sidebar_name(x)[:cap]) for x in agents), default=0)
    for i, a in enumerate(agents):
        group = [x for x in agents if x.project.root == a.project.root]
        shut = folded.get(a.project.root, False)
        shown = [x for x in group if x.status in model.NEEDS_YOU] if shut else group
        shown = shown or group[:1]
        if a not in shown:
            out.append((a, f"{i:04d}", "", "", "", True, ""))
            continue
        head = tally = ""
        if a is shown[0]:
            more = len(group) - len(shown)
            head = f"{'▸' if shut else '▾'} {a.project.name[:room(14, 30)]}"
            tally = "  ".join(filter(None, (side_counts(group), f"+{more} folded" if more else "")))
        if mode == "urgent":
            mine = [x for x in shown if band(x) == band(a)]
            # a quiet caption over each band ("working 3"), its sessions an indented list below it
            sub = f"{band(a)} {len(mine)}" if a is mine[0] else ""
        else:
            sub = ""
        name = sidebar_name(a)[:cap]
        pad_name = " " * (width - len(name))
        # Trailing PAD (\u2800) anchors the right edge so herdr preserves all internal spaces and
        # every context bar forms one straight vertical column.
        line = f"{SIDE_ICON.get(a.status, '○')} {name}" + pad_name + PAD
        # herdr indents an entry's 2nd and later rows by two columns: whichever row comes first in
        # an entry without the heading gets PAD * 2 so every band and session row aligns to col 2.
        if not head:
            if sub:
                sub = PAD * 2 + sub
            else:
                line = PAD * 2 + line
        out.append((a, f"{i:04d}", head, line, sub, False, tally))
    return out


def space_order(world) -> list[str]:
    """herdr's Spaces in model.rank order: a repo with its worktree Spaces moves as one block (the
    block of its most urgent Space), the repo's own Space first, its worktrees by rank below it.
    Equal ranks keep their current order, so nothing moves without a reason."""
    ws = sorted(world.workspaces, key=lambda w: w.number)
    pos = {w.id: i for i, w in enumerate(ws)}
    none = (99,)
    best: dict[str, tuple] = {}
    for a in world.agents:
        if a.workspace_id:
            best[a.workspace_id] = min(best.get(a.workspace_id, none), model.rank(a))
    blocks: dict[str, list] = {}
    for w in ws:
        blocks.setdefault(w.project.root if w.project else w.id, []).append(w)
    key = lambda w: (best.get(w.id, none), pos[w.id])  # noqa: E731
    out = []
    for members in sorted(blocks.values(), key=lambda m: min(key(w) for w in m)):
        out += [w.id for w in members if not w.linked_worktree]
        out += [w.id for w in sorted((w for w in members if w.linked_worktree), key=key)]
    return out


def _sort_spaces(world) -> int:
    """Move herdr's Spaces into space_order with as few moves as possible. Returns the moves."""
    cur = [w.id for w in sorted(world.workspaces, key=lambda w: w.number)]
    want = space_order(world)
    moves = 0
    for i, wid in enumerate(want):
        if i < len(cur) and cur[i] != wid and wid in cur:
            herdr.request("workspace.move", {"workspace_id": wid, "insert_index": i})
            cur.remove(wid)
            cur.insert(i, wid)
            moves += 1
    return moves


VIEW_LABEL = "by project"


def _set_view(world=None) -> None:
    """Make herdr's Agents panel follow the tree order."""
    herdr.request("agent.view.set", {
        "source": SOURCE, "label": VIEW_LABEL,
        "filter": {"op": "not", "filter": {"op": "eq", "field": {"token": "hide"}, "value": "1"}},
        "sort": [{"field": {"token": "order"}, "order": "asc"}]}, timeout=6)


def ensure_view() -> bool:
    """herdr drops a plugin's Agents view when the plugin is reloaded or re-linked and when the
    server restarts. A clear from a source that owns nothing changes nothing but reports what is
    active (~5 ms), so the view is re-applied exactly when it is missing. True = it was missing."""
    try:
        cur = herdr.request("agent.view.clear", {"source": "plugin:navigator.probe"}, timeout=4)
        if cur.get("active") and cur.get("source") == SOURCE and cur.get("label") == VIEW_LABEL:
            return False
        _set_view()
        return True
    except (herdr.HerdrError, OSError, ValueError) as e:
        print(f"navigator: agent view not checked: {e}")
        return False


def _named(ws: str | None = None, label: str | None = None) -> dict:
    """Labels the Navigator gave workspaces, so it may update them but never your own names."""
    f = settings.state_dir() / "named.json"
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    if ws:
        d[ws] = label
        f.write_text(json.dumps(d), encoding="utf-8")
    return d


def sync(force: bool = False) -> None:
    started = time.time()
    world = model.build()
    if settings.load().merge_duplicates:  # one Space per folder (merge.py)
        from . import merge
        try:
            done = merge.merge(world) if merge.duplicates(world) else []
        except Exception as e:
            done = []
            print(f"navigator: merging Spaces failed: {e}")
        if done:
            herdr.run("notification", "show", "Space joined", "--body", "; ".join(done)[:200], check=False)
            world = model.build()
    try:  # which session runs in which pane, so a server restart can bring them back named
        from . import restore
        restore.record_panes(world, world.snapshot or herdr.snapshot())
    except Exception as e:
        print(f"navigator: recording panes failed: {e}")
    cfg = settings.load()
    from . import startup
    folded = startup.ui_state().get("agents_folded", {})
    old = {} if force else _load_sent()
    force = force or not old
    sent: dict[str, str] = {}
    seq = ""
    global _SEQ
    _SEQ = (str(n) for n in itertools.count(int(started * 1000) * 1000))  # rises across runs and reports

    # The working dot sits on the project's own Space, as on the Agents panel's project heading;
    # a worktree Space shows it only when its project has no Space of its own open. ↳ stays with
    # each session (its row, or the heading of a Space named after its only session).
    primaries = {x.project.root for x in world.workspaces if x.project and not x.linked_worktree}
    for w in world.workspaces:
        if not w.project:
            continue
        p = w.project
        # herdr's automatic label is the folder name; linked-worktree children keep theirs
        # because the sidebar already indents them under their repo
        if cfg.auto_name and not w.linked_worktree:
            if w.label == os.path.basename(w.cwd.rstrip("\\/")) and p.label != w.label:
                herdr.run("workspace", "rename", w.id, p.label, check=False)
        here = [a for a in world.agents if a.workspace_id == w.id]
        v = world.view(p.root)
        # sessions in other windows belong to the workspace of their worktree, else the primary
        open_wts = {x.project.worktree for x in world.workspaces if x.project and x.project.root == p.root}
        mine = [a for a in (v.agents if v else []) if (
            a.project.worktree == p.worktree if p.worktree else a.project.worktree not in open_wts - {""})]
        outside = [a for a in mine if not a.in_herdr and not a.mirror_pane]
        rows = session_rows(w.label, here + outside, folded.get(p.root, False))
        lines = [r[0] for r in rows]
        _report("workspace", w.id, "agents",
                space_summary(here + outside) if cfg.compact_spaces else side_counts(here),
                old, sent, seq)
        if w.linked_worktree and p.root in primaries:
            whole = []
        elif w.linked_worktree:
            whole = here + outside
        else:  # the whole project: every Space of it, and its sessions in other windows
            whole = [a for a in world.agents if a.project.root == p.root]
        _report("workspace", w.id, "pulse", "", old, sent, seq)  # no dot: herdr's state_icon says it
        _report("workspace", w.id, "work",
                space_work(here + outside) if cfg.compact_spaces else ("" if rows else " ".join(filter(None, map(work_mark, here)))),
                old, sent, seq)
        for gone in ("ctx", "git"):  # "" clears what an earlier build sent
            _report("workspace", w.id, gone, "", old, sent, seq)
        for i in range(SESSION_ROWS):
            _report("workspace", w.id, f"c{i + 1}", "", old, sent, seq)
            _report("workspace", w.id, f"b{i + 1}",
                    "" if cfg.compact_spaces else (rows[i][1] if i < len(rows) else ""), old, sent, seq)
        _report("workspace", w.id, "outside", "", old, sent, seq)  # now part of the session rows
        compact_lines = space_alerts(here + outside) if cfg.compact_spaces else lines
        for i in range(SESSION_ROWS):
            _report("workspace", w.id, f"s{i + 1}",
                    compact_lines[i] if i < len(compact_lines) else "", old, sent, seq)
        # a worktree workspace is named after the session(s) working in it, as your CLI shows them
        if w.linked_worktree and cfg.auto_name:
            names = sorted({a.display for a in mine if a.display})
            want = " · ".join(names)[:32] if names else os.path.basename(w.cwd.rstrip("\\/"))
            ours = _named().get(w.id)
            if want != w.label and (w.label == os.path.basename(w.cwd.rstrip("\\/")) or w.label == ours):
                herdr.run("workspace", "rename", w.id, want, check=False)
                _named(w.id, want)

    replies_file = settings.state_dir() / "replies.json"
    try:
        before = json.loads(replies_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        before = None
    for a in world.agents:  # herdr's own agent list and pane borders say "question" too
        if not a.in_herdr:
            continue
        # only an open question dialog counts (never a guess from a message's wording); herdr says
        # "done" (or "working") while one is open, so every state is labelled
        if a.question:
            label, states = "question", ("idle", "done", "working", "blocked")
        elif a.status == "inactive":  # herdr says idle; its Agents panel and pane border say inactive
            label, states = "inactive", ("idle",)
        elif a.bg_working:  # herdr says idle while a background shell or agent still runs
            label, states = "working", ("idle",)
        else:
            label, states = "", ()
        k = f"pane:{a.pane_id}:state-label"
        if old.get(k) != label:
            params = ({"agent": a.cli, "state_labels": {s: label for s in states}} if label
                      else {"clear_state_labels": True})
            try:
                herdr.request("pane.report_metadata", {"pane_id": a.pane_id, "source": SOURCE,
                                                       "seq": int(next(_SEQ)), **params}, timeout=6)
            except (herdr.HerdrError, OSError, ValueError):
                args = (["--agent", a.cli] + [x for s in states for x in ("--state-label", f"{s}={label}")]
                        if label else ["--clear-state-labels"])
                herdr.run("pane", "report-metadata", a.pane_id, "--source", SOURCE, *args, "--seq", next(_SEQ),
                          check=False)
        sent[k] = label
        if (a.question and before is not None and a.pane_id not in before
                and settings.load().alerts.get("toast_reply", True)):
            title, body = f"{a.display[:40]} asks you a question", a.question.text[:120]
            herdr.run("notification", "show", title, "--body", body, "--sound", "request", check=False)
    replies = {(a.pane_id or f"out:{a.cli}:{a.session_id}"): {
                   "name": a.display, "workspace_id": a.workspace_id,
                   "why": "asks you a question" if a.question else "waits for you"}
               for a in world.agents if a.question or (not a.in_herdr and a.status == "blocked")}
    if replies != before:  # who has a question open (here or in another window): read by alerts.check_waiting
        try:
            replies_file.write_text(json.dumps(replies), encoding="utf-8")
        except OSError:
            pass

    # herdr's Agents panel, nested by project: heading row, ├/└ branches (one line per session, no worktree row)
    working = {a.project.root for a in world.agents if a.in_herdr and a.status == "working"}
    for a, order, head, line, sub, hidden, tally in agent_tree(world.agents, folded):
        _report("pane", a.pane_id, "hide", "1" if hidden else "", old, sent, seq)
        _report("pane", a.pane_id, "order", order, old, sent, seq)
        _report("pane", a.pane_id, "grp", head + (GLOW_FLAG if head and a.project.root in working else ""),
                old, sent, seq)
        _report("pane", a.pane_id, "gpulse", "", old, sent, seq)  # "" clears the dot an earlier build sent
        _report("pane", a.pane_id, "gcount", tally, old, sent, seq)
        _report("pane", a.pane_id, "line", line, old, sent, seq)
        _report("pane", a.pane_id, "ctx", ctx_mark(a), old, sent, seq)
        _report("pane", a.pane_id, "mark", "" if hidden else state_mark(a), old, sent, seq)
        _report("pane", a.pane_id, "spulse", "" if hidden else row_pulse(a), old, sent, seq)
        _report("pane", a.pane_id, "band", sub, old, sent, seq)
        for gone in ("since", "cli", "lane", "gap"):  # "" clears what an earlier build sent
            _report("pane", a.pane_id, gone, "", old, sent, seq)
    if force:  # otherwise the daemon checks every VIEW_EVERY: each probe redraws herdr's UI
        ensure_view()

    snap_agents = {a.get("pane_id"): a for a in (world.snapshot or {}).get("agents", []) if a.get("pane_id")}
    for a in world.agents:
        if a.in_herdr:  # mirror panes report their own tokens
            subs = work_mark(a)  # the $subagents token: ↳N background work
            _report("pane", a.pane_id, "project", a.project.label, old, sent, seq)
            _report("pane", a.pane_id, "session", sidebar_name(a), old, sent, seq)
            _report("pane", a.pane_id, "subagents", subs, old, sent, seq)
            if a.session_id and a.cli in ("agy", "gemini") and not (snap_agents.get(a.pane_id, {}).get("agent_session") or {}).get("value"):
                sk = f"pane:{a.pane_id}:agent-session"
                if old.get(sk) != a.session_id:
                    args = ["pane", "report-agent-session", a.pane_id, "--source", SOURCE,
                            "--agent", a.cli, "--seq", next(_SEQ), "--agent-session-id", a.session_id]
                    if a.transcript:
                        args += ["--agent-session-path", a.transcript]
                    herdr.run(*args, check=False)
                sent[sk] = a.session_id
    _flush(sent)
    _save_sent(sent, started, force)
    if cfg.sort_spaces:
        try:
            _sort_spaces(world)
        except Exception as e:
            print(f"navigator: spaces not sorted: {e}")


def spawn_background() -> None:
    """Run a sync detached (from the status line, which must stay fast)."""
    from . import daemon
    if daemon.poke():
        return  # the resident daemon syncs within a second
    import subprocess
    root = Path(__file__).resolve().parent.parent
    py = root / ".venv" / ("Scripts/pythonw.exe" if os.name == "nt" else "bin/python")
    flags = spawn.BACKGROUND
    subprocess.Popen([str(py), "-m", "navigator.sync"], cwd=str(root),
                     env={**os.environ, "PYTHONPATH": str(root), "PYTHONUTF8": "1"}, creationflags=flags,
                     close_fds=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


LOCK_STALE = 60  # seconds: a lock older than this belongs to a sync that died


def _lock() -> bool:
    f = settings.state_dir() / "sync.lock"
    try:
        fd = os.open(f, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return True
    except FileExistsError:
        try:
            if time.time() - f.stat().st_mtime > LOCK_STALE:
                f.unlink()
                return _lock()
        except OSError:
            pass
        return False
    except OSError:
        return True  # no state dir to lock in: just run


def coalesced(force: bool = False) -> bool:
    """A burst of herdr events (ten agents changing state at once) starts ten hooks: one syncs,
    the others only leave a note, and the one syncing runs once more after a note. No pile-up,
    and nothing reported from a stale view of the world. False when another sync held the lock
    (it will run again for us, but not with `force`)."""
    note = settings.state_dir() / "sync.again"
    lock = settings.state_dir() / "sync.lock"
    ran = False
    while True:
        if not _lock():
            try:
                note.touch()
            except OSError:
                pass
            return ran
        try:
            for _ in range(5):
                note.unlink(missing_ok=True)
                sync(force=force)
                ran, force = True, False
                if not note.exists():
                    break
        finally:
            lock.unlink(missing_ok=True)
        if not note.exists():  # a hook that came in while the lock was being released
            return ran


def main() -> None:
    try:
        startup = os.environ.get("HERDR_PLUGIN_EVENT") == "startup"
        # after a server start herdr has no metadata: re-report everything
        coalesced(force=startup)
        if startup:
            herdr.run("notification", "show", "herdr navigator ready", "--body",
                      "Press F1 for the Navigator: projects, agents, resume. F4 lists every key.",
                      check=False)
    except Exception as e:  # a hook must never take anything down; herdr logs stderr
        print(f"navigator sync failed: {e}")


if __name__ == "__main__":
    main()
