"""Tests for Antigravity (agy) CLI onboarding in herdr-navigator."""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

import pytest

from navigator import app as nav_app
from navigator import insight, sessions, settings, startup


def test_agy_visual_constants_and_tag():
    assert "agy" in nav_app.CLI_STYLE
    assert nav_app.CLI_ORDER.index("agy") < nav_app.CLI_ORDER.index("codex")
    assert nav_app.CLI_NEW_KEY["agy"] == "A"
    tag = nav_app.cli_tag("agy")
    assert tag.plain == "agy   "
    assert tag.style == nav_app.CLI_STYLE["agy"]


def test_agy_launch_and_new_commands_do_not_affect_claude(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda exe: f"/usr/bin/{exe}")
    cmd_new = startup.new_command(
        "agy",
        name="My Agy",
        prefs={
            "model": "gemini-4-neon-medium",
            "effort": "high",
            "permission_mode": "bypassPermissions",
            "remote_control": True,
            "sandbox": True,
            "args": "--no-server --add-dir extra",
        },
    )
    assert cmd_new.startswith("agy --server ")
    assert '--model "gemini-4-neon-medium"' in cmd_new
    assert "--effort high" in cmd_new
    assert "--dangerously-skip-permissions" in cmd_new
    assert "--remote-control" in cmd_new
    assert "--sandbox" in cmd_new
    assert "--add-dir extra" in cmd_new

    cmd_mode = startup.launch_command(
        "agy",
        "conv-123",
        prefs={"permission_mode": "auto"},
    )
    assert cmd_mode == "agy --server --conversation conv-123 --mode auto"

    cmd_local = startup.launch_command(
        "agy",
        "conv-123",
        prefs={"permission_mode": "auto", "remote_control": False},
    )
    assert cmd_local == "agy --server --conversation conv-123 --mode auto"

    # Claude options remain untouched
    cmd_claude = startup.launch_command(
        "claude",
        "sid-1",
        name="Demo",
        prefs={"model": "opus", "permission_mode": "bypassPermissions", "remote_control": False},
    )
    assert "--resume sid-1" in cmd_claude
    assert "--permission-mode bypassPermissions" in cmd_claude
    assert "--dangerously-skip-permissions" not in cmd_claude


def test_agy_sessions_reader(tmp_path: Path, monkeypatch):
    agy_home = tmp_path / "antigravity"
    agy_home.mkdir()
    db = agy_home / "conversation_summaries.db"
    ws_dir = tmp_path / "my-repo"
    ws_dir.mkdir()
    uri = ws_dir.as_uri()

    tr = agy_home / "brain" / "conv-main" / ".system_generated" / "logs" / "transcript.jsonl"
    tr.parent.mkdir(parents=True)
    tr.write_text('{"type":"USER_INPUT","content":"hello"}\n', encoding="utf-8")

    con = sqlite3.connect(db)
    con.execute(
        """CREATE TABLE conversation_summaries (
            conversation_id TEXT PRIMARY KEY,
            title TEXT,
            preview TEXT,
            last_modified_time TEXT,
            last_user_input_time TEXT,
            workspace_uris TEXT,
            parent_conversation_id TEXT,
            nesting_depth INTEGER,
            source TEXT
        )"""
    )
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    con.execute(
        "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("conv-main", "Fix Auth", "Fix auth flow", now_iso, now_iso, uri, "", 0, "cli"),
    )
    con.execute(
        "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("conv-sub", "Subagent", "Sub", now_iso, now_iso, uri, "conv-main", 1, "cli"),
    )
    con.execute(
        "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("conv-empty-ws", "No Workspace", "No ws", now_iso, now_iso, "", "", 0, "cli"),
    )
    con.commit()
    con.close()

    monkeypatch.setenv("ANTIGRAVITY_HOME", str(agy_home))
    found = sessions._agy_sessions(time.time() - 3600)
    by_id = {s.id: s for s in found}
    assert "conv-main" in by_id
    assert by_id["conv-main"].cli == "agy"
    assert by_id["conv-main"].title == "Fix Auth"
    assert by_id["conv-main"].path == str(tr)
    assert not by_id["conv-main"].subagent
    assert Path(by_id["conv-main"].cwd).resolve() == ws_dir.resolve()

    assert "conv-sub" in by_id
    assert by_id["conv-sub"].subagent is True
    assert by_id["conv-sub"].parent_id == "conv-main"
    assert "conv-empty-ws" in by_id
    assert Path(by_id["conv-empty-ws"].cwd) == Path.home()


def test_agy_insight_context_and_last_answer(tmp_path: Path):
    tr = tmp_path / "transcript.jsonl"
    lines = [
        json.dumps({"type": "USER_INPUT", "created_at": "2026-12-08T20:00:00Z", "content": "hi"}),
        json.dumps({
            "type": "PLANNER_RESPONSE",
            "created_at": "2026-12-08T20:01:00Z",
            "model": "gemini-4-neon-medium",
            "input_tokens": 12000,
            "cache_read_tokens": 48000,
            "output_tokens": 500,
            "content": "All done with the refactor.",
        }),
    ]
    tr.write_text("\n".join(lines) + "\n", encoding="utf-8")

    ctx = insight.context("agy", str(tr), "conv-main")
    assert ctx is not None
    assert ctx.used == 60000
    assert ctx.window == 1_048_576

    assert insight.last_answer("agy", str(tr)) == "All done with the refactor."
    assert insight.last_answer_at("agy", str(tr)) > 0


def test_new_session_dialog_toggles_agy_options():
    import asyncio
    from textual.app import App
    from textual.widgets import Input, Select
    from navigator.startup_ui import NewSession

    class Harness(App):
        pass

    result = {}

    async def scenario():
        app = Harness()
        async with app.run_test(size=(120, 40)) as pilot:
            app.push_screen(
                NewSession(["claude", "agy"], str(Path.cwd()), "demo", False),
                lambda r: result.update(r or {}),
            )
            await pilot.pause()
            scr = app.screen
            assert scr.query_one("#ns-claude").display is True
            assert scr.query_one("#ns-agy").display is False

            scr.query_one("#ns-cli", Select).value = "agy"
            await pilot.pause()
            assert scr.query_one("#ns-claude").display is False
            assert scr.query_one("#ns-agy").display is True

            scr.query_one("#ns-agy-model", Input).value = "gemini-4-neon-high"
            scr.query_one("#ns-agy-perm", Select).value = "bypassPermissions"
            scr._go()
            await pilot.pause()

    asyncio.run(scenario())
    assert result["cli"] == "agy"
    assert result["prefs"]["model"] == "gemini-4-neon-high"
    assert result["prefs"]["permission_mode"] == "bypassPermissions"


def test_agy_cli_and_app_roots_both_scanned(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("ANTIGRAVITY_HOME", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CLI_HOME", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    ws_dir = tmp_path / "repo"
    ws_dir.mkdir()
    uri = ws_dir.as_uri()
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def make_db(root: Path, rows: list[tuple]):
        root.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(root / "conversation_summaries.db")
        con.execute(
            """CREATE TABLE conversation_summaries (
                conversation_id TEXT PRIMARY KEY,
                title TEXT,
                preview TEXT,
                last_modified_time TEXT,
                last_user_input_time TEXT,
                workspace_uris TEXT,
                parent_conversation_id TEXT,
                nesting_depth INTEGER,
                source TEXT
            )"""
        )
        con.executemany("INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
        con.commit()
        con.close()

    make_db(tmp_path / ".gemini" / "antigravity-cli", [
        ("c-cli", "gem-microflow", "prev", now_iso, now_iso, uri, "", 0, ""),
    ])
    make_db(tmp_path / ".gemini" / "antigravity", [
        ("c-app", "Desktop Chat", "prev", now_iso, now_iso, uri, "", 0, ""),
    ])

    found = {s.id: s for s in sessions._agy_sessions(time.time() - 3600)}
    assert "c-cli" in found
    assert found["c-cli"].title == "gem-microflow"
    assert "c-app" in found
    assert found["c-app"].title == "Desktop Chat"


def test_all_gemini_models_context_and_usage(tmp_path: Path, monkeypatch):
    from navigator import live, usage

    for m in ("gemini-4-hydrogen-medium", "gemini-4-neon-high", "gemini-4-carbon-high", "gemini-3-pro", "gemini-2.5-flash"):
        assert insight._known_window(m) == 1_048_576

    monkeypatch.setenv("HERDR_PLUGIN_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("ANTIGRAVITY_HOME", str(tmp_path / "agy"))
    monkeypatch.setenv("GEMINI_CLI_HOME", str(tmp_path / "gem"))

    tr = tmp_path / "agy" / "brain" / "c-1" / ".system_generated" / "logs" / "transcript.jsonl"
    tr.parent.mkdir(parents=True)
    today_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    tr.write_text(
        json.dumps({
            "step_index": 1,
            "type": "PLANNER_RESPONSE",
            "created_at": today_iso,
            "model": "gemini-4-hydrogen-medium",
            "input_tokens": 10000,
            "cache_read_tokens": 40000,
            "output_tokens": 300,
            "content": "Done.",
            "tool_calls": [{"name": "read_file", "args": {"Path": "foo.py"}}],
        }) + "\n",
        encoding="utf-8",
    )

    ctx = insight.context("agy", str(tr), "c-1")
    assert ctx is not None
    assert ctx.window == 1_048_576
    assert ctx.model == "gemini-4-hydrogen-medium"
    assert live.activity(str(tr)) == "▸ read_file"

    data = usage.collect(time.time())
    assert ("agy", "c-1") in data
    wk = data[("agy", "c-1")].days
    assert sum(t.fresh for t in wk.values()) == 10000
    assert sum(t.cached for t in wk.values()) == 40000
    assert sum(t.out for t in wk.values()) == 300


def test_match_pane_session_and_sidebar_name(tmp_path: Path):
    from navigator import model, projects, sync

    ws = tmp_path / "AlgoTrader"
    ws.mkdir()
    s1 = sessions.Session(
        cli="agy", id="sid-1", cwd=str(ws), title="gem-microflow",
        last_prompt="", branch="", mtime=time.time(), path=str(tmp_path / "t1.jsonl"), named=True,
    )
    pane = {
        "agent": "agy",
        "cwd": str(ws),
        "terminal_title_stripped": "C:\\WINDOWS\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
    }
    assert model._match_pane_session(pane, "gem-microflow", [s1], set()) == "sid-1"
    assert model._clean_term_title("agy", pane["terminal_title_stripped"], "gem-microflow") == "gem-microflow"

    a = model.Agent(cli="agy", status="working", project=projects.resolve(str(ws)), name="gem-microflow")
    assert sync.sidebar_name(a) == "[G] gem-microflow"
    c = model.Agent(cli="claude", status="working", project=projects.resolve(str(ws)), name="MICROFLOW")
    assert sync.sidebar_name(c) == "[C] MICROFLOW"


def test_stable_agent_sort_and_no_band_headers(tmp_path: Path, monkeypatch):
    from navigator import model, projects, sync

    monkeypatch.setenv("HERDR_PLUGIN_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "cfg").mkdir()
    (tmp_path / "cfg" / "navigator.toml").write_text('[sidebar]\nagent_sort = "stable"\n', encoding="utf-8")
    settings.load.cache_clear()

    proj = projects.resolve(str(tmp_path))
    a1 = model.Agent(cli="claude", status="idle", project=proj, name="A-First", pane_id="p1", tab_number=1, seq=10)
    a2 = model.Agent(cli="agy", status="working", project=proj, name="B-Second", pane_id="p2", tab_number=2, seq=99)
    a3 = model.Agent(cli="claude", status="blocked", project=proj, name="C-Third", pane_id="p3", tab_number=3, seq=5)

    rows = sync.agent_tree([a1, a2, a3])
    names = [r[0].name for r in rows]
    # blocked bubbles to top; idle/working stay in stable tab_number order
    assert names == ["C-Third", "A-First", "B-Second"]
    # no band captions in stable mode so rows align cleanly
    assert all(r[4] == "" for r in rows)
    # explicit status text is shown via state_mark in stable mode
    assert sync.state_mark(a1) == "idle"
    assert sync.state_mark(a2) == "working"
    assert sync.state_mark(a3) == "! blocked"
    settings.load.cache_clear()


def test_new_session_opens_independent_space_when_enabled(tmp_path: Path, monkeypatch):
    from navigator import herdr, launch, model, projects

    monkeypatch.setenv("HERDR_PLUGIN_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "cfg").mkdir()
    (tmp_path / "cfg" / "navigator.toml").write_text("[workspaces]\nopen_in_new_space = true\n", encoding="utf-8")
    settings.load.cache_clear()

    calls = []
    monkeypatch.setattr(herdr, "create_workspace", lambda cwd, label=None, focus=True: calls.append(("ws", cwd, label)) or {"workspace": {"workspace_id": "w99"}, "root_pane": {"pane_id": "w99:p1"}})
    monkeypatch.setattr(herdr, "pane_run", lambda pane, cmd: calls.append(("run", pane, cmd)))
    monkeypatch.setattr(herdr, "focus_workspace", lambda ws: calls.append(("focus", ws)))

    monkeypatch.setattr(startup, "ensure_agy_shared_server", lambda: True)
    proj = projects.resolve(str(tmp_path))
    world = model.World([], [], [], [], {}, "", {})
    out = launch.new_session(world, proj, str(tmp_path), "agy", name="My Gem")
    assert "w99:p1" in out
    assert calls[0][0] == "ws"
    assert calls[1][0:2] == ("run", "w99:p1")
    assert "agy --server" in calls[1][2]
    assert "--remote-control" not in calls[1][2]
    assert "AGY_CLI_AUTO_COMPACT_OVERRIDE" in calls[1][2]
    settings.load.cache_clear()


def test_herdr_settings_in_system_tab(tmp_path: Path, monkeypatch):
    import asyncio
    from textual.app import App
    from textual.widgets import Checkbox, Select
    from navigator import herdr, setup
    from navigator.settings_ui import SettingsPane

    cfg_path = tmp_path / "herdr" / "config.toml"
    cfg_path.parent.mkdir(parents=True)
    cfg_path.write_text('[theme]\nname = "catppuccin"\nauto_switch = false\n[ui]\nshow_agent_labels_on_pane_borders = true\n', encoding="utf-8")

    monkeypatch.setenv("HERDR_CONFIG_PATH", str(cfg_path))
    monkeypatch.setenv("HERDR_PLUGIN_CONFIG_DIR", str(tmp_path / "nav_cfg"))
    monkeypatch.setenv("HERDR_PLUGIN_STATE_DIR", str(tmp_path / "nav_state"))
    reloaded = []
    monkeypatch.setattr(herdr, "run", lambda *a, **k: reloaded.append(a) or {})
    monkeypatch.setattr(setup, "main", lambda argv=None: 0)

    class Harness(App):
        def compose(self):
            yield SettingsPane()

        def render_keys(self):
            pass

        def load_world(self):
            pass

    async def scenario():
        app = Harness()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            pane = app.query_one(SettingsPane)
            assert pane.query_one("#sy-theme", Select).value == "catppuccin"
            pane.query_one("#sy-theme", Select).value = "terminal"
            pane.query_one("#sy-sound", Checkbox).value = True
            pane.save_herdr_settings()
            await pilot.pause()

    asyncio.run(scenario())
    text = cfg_path.read_text(encoding="utf-8")
    assert 'name = "terminal"' in text
    assert "enabled = true" in text
    assert ("server", "reload-config") in reloaded


def test_status_bar_google_context_and_custom_themes(tmp_path: Path):
    from navigator import status, themes

    assert status._format_model("agy", "gemini-4-hydrogen-medium") == "Gemini 4 Hydrogen (Medium)"
    assert status._format_model("agy", "gemini-4-neon-high") == "Gemini 4 Neon (High)"
    assert status._format_model("claude", "claude-opus-4-6") == "Claude Opus 4.6"

    tr = tmp_path / "transcript.jsonl"
    tr.write_text(
        json.dumps({
            "type": "PLANNER_RESPONSE",
            "model": "gemini-4-hydrogen-medium",
            "input_tokens": 25000,
            "cache_read_tokens": 75000,
            "output_tokens": 200,
        }) + "\n",
        encoding="utf-8",
    )
    snap = {
        "focused_pane_id": "w1:p1",
        "agents": [{
            "pane_id": "w1:p1",
            "agent": "agy",
            "agent_session": {"value": "s1", "path": str(tr)},
        }],
        "tabs": [],
    }
    fc = status._focused_context(snap)
    assert "Gemini 4 Hydrogen (Medium)" in fc
    assert "100K/1.0M" in fc

    cfg = {"theme": {"name": themes.CUSTOM_THEMES["pure-black"]["base"], "custom": themes.CUSTOM_THEMES["pure-black"]["custom"]}}
    assert themes.detect_theme(cfg) == "pure-black"


def test_launch_with_env_sets_agy_auto_compact_override(tmp_path: Path, monkeypatch):
    from navigator import launch

    monkeypatch.setenv("HERDR_PLUGIN_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "cfg").mkdir()
    (tmp_path / "cfg" / "navigator.toml").write_text("[compact]\nauto_compact_tokens = 400000\n", encoding="utf-8")
    settings.load.cache_clear()

    agy_cmd = launch._with_env("agy", "agy --remote-control")
    assert "AGY_CLI_AUTO_COMPACT_OVERRIDE" in agy_cmd
    assert "400000" in agy_cmd
    assert launch._with_env("claude", "claude --remote-control") == "claude --remote-control"
    settings.load.cache_clear()


def test_agy_turn_detects_working_and_idle(tmp_path: Path):
    from navigator import insight

    tr = tmp_path / "transcript.jsonl"
    tr.write_text(json.dumps({"type": "USER_INPUT", "content": "go"}) + "\n", encoding="utf-8")
    assert insight.agy_turn(str(tr)) == "working"

    tr.write_text(json.dumps({"type": "GENERIC", "status": "DONE", "content": "ok"}) + "\n", encoding="utf-8")
    assert insight.agy_turn(str(tr)) == "working"

    tr.write_text(json.dumps({"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "run_command"}]}) + "\n", encoding="utf-8")
    assert insight.agy_turn(str(tr)) == "working"

    tr.write_text(json.dumps({"type": "PLANNER_RESPONSE", "status": "DONE", "content": "all done"}) + "\n", encoding="utf-8")
    assert insight.agy_turn(str(tr)) == "idle"


def test_agy_pending_ask_question(tmp_path: Path):
    from navigator import asks

    tr = tmp_path / "transcript.jsonl"
    tr.write_text(
        json.dumps({
            "type": "PLANNER_RESPONSE",
            "tool_calls": [{
                "name": "ask_question",
                "args": {"questions": [{"question": "Which option?", "options": ["A", "B"]}]},
            }],
        }) + "\n",
        encoding="utf-8",
    )
    q = asks.pending("agy", str(tr))
    assert q is not None
    assert q.text == "Which option?"
    assert q.options == ["A", "B"]

    with tr.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "USER_INPUT", "content": "A"}) + "\n")
    assert asks.pending("agy", str(tr)) is None


def test_agy_children_and_pane_hint_matching(tmp_path: Path):
    from navigator import live, model

    tr = tmp_path / "child.jsonl"
    tr.write_text(json.dumps({"type": "USER_INPUT", "content": "audit"}) + "\n", encoding="utf-8")
    now = time.time()
    parent_s = sessions.Session(cli="agy", id="p-1", cwd=str(tmp_path), title="Main", last_prompt="", branch="", mtime=now - 10, path=str(tmp_path / "p.jsonl"))
    other_s = sessions.Session(cli="agy", id="p-2", cwd=str(tmp_path), title="Other", last_prompt="", branch="", mtime=now, path=str(tmp_path / "o.jsonl"))
    child_s = sessions.Session(cli="agy", id="c-1", cwd=str(tmp_path), title="Scout", last_prompt="", branch="", mtime=now, path=str(tr), subagent=True, parent_id="p-1")

    kids = live.agy_children([parent_s, other_s, child_s], now)
    assert "p-1" in kids and len(kids["p-1"]) == 1
    assert kids["p-1"][0].name == "Scout"

    pane = {"pane_id": "w6:p1", "agent": "agy", "cwd": str(tmp_path), "terminal_title": "powershell.exe"}
    matched = model._match_pane_session(pane, "", [parent_s, other_s], set(), pane_hints={"w6:p1": {"sid": "p-1"}})
    assert matched == "p-1"


def test_launch_with_env_strips_server_on_failure_and_sets_title(tmp_path: Path, monkeypatch):
    import os
    from navigator import launch, startup

    monkeypatch.setattr(startup, "ensure_agy_shared_server", lambda: False)
    cmd = launch._with_env("agy", "agy --server --conversation abc", title="gem-microflow")
    assert "--server" not in cmd
    assert "--conversation abc" in cmd
    if os.name == "nt":
        assert "WindowTitle='gem-microflow'" in cmd


def test_agy_jobs_detects_running_and_completed_background_tasks(tmp_path: Path):
    from navigator import live

    tr = tmp_path / "transcript.jsonl"
    tid = "36cb4583-325e-40c7-9f9b-5102287be936/task-99"
    tid2 = "36cb4583-325e-40c7-9f9b-5102287be936/task-100"
    tr.write_text(
        json.dumps({"type": "GENERIC", "status": "RUNNING",
                    "content": f"Created At: 2026-12-19T14:00:00+01:00\nTool is running as a background task with task id: {tid}\n"}) + "\n"
        + json.dumps({"type": "GENERIC", "status": "RUNNING",
                      "content": f"Created At: 2026-12-19T14:00:01+01:00\nTool is running as a background task with task id: {tid2}\n"}) + "\n",
        encoding="utf-8",
    )
    now = time.time()
    assert live.agy_jobs(str(tr), now) == 2

    with tr.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "SYSTEM_MESSAGE", "status": "DONE",
                             "content": f'Task id "{tid}" finished with result:\nOK'}) + "\n")
        fh.write(json.dumps({"type": "GENERIC", "status": "DONE",
                             "content": f'Created At: 2026-12-19T14:01:00+01:00\nTask "{tid2}" cancelled'}) + "\n")
        # Quoted stdout mentioning an old task id must NOT re-add it
        fh.write(json.dumps({"type": "GENERIC", "status": "DONE",
                             "content": f"Tool is running as a background task with task id: {tid}\n"}) + "\n")
    assert live.agy_jobs(str(tr), now + 1) == 0
