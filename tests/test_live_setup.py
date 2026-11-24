import types
import json
import os
import time

import pytest
import tomlkit

from navigator import live, projects, sessions, settings, setup


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HERDR_PLUGIN_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("HERDR_PLUGIN_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(tmp_path / "pi"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("QWEN_HOME", str(tmp_path / "qwen"))
    monkeypatch.setenv("GEMINI_CLI_HOME", str(tmp_path / "gemini"))
    monkeypatch.setenv("COPILOT_HOME", str(tmp_path / "copilot"))
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes"))
    monkeypatch.delenv("QWEN_RUNTIME_DIR", raising=False)
    (tmp_path / "cfg").mkdir()
    (tmp_path / "cfg" / "navigator.toml").write_text("[hide]\npatterns = []\n", encoding="utf-8")
    settings.load.cache_clear()
    projects.clear_cache()
    yield
    settings.load.cache_clear()
    projects.clear_cache()


def jl(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")


def test_activity_reports_last_tool_call(tmp_path):
    f = tmp_path / "t.jsonl"
    jl(f, [
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "thinking out loud"}]}},
        {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Bash", "input": {"command": "pytest -q", "description": "Run tests"}}]}},
    ])
    assert live.activity(str(f)) == "▸ Bash: Run tests"


def test_activity_codex_function_call(tmp_path):
    f = tmp_path / "r.jsonl"
    jl(f, [{"type": "response_item", "payload": {"type": "function_call", "name": "shell",
                                                   "arguments": json.dumps({"command": "ls"})}}])
    assert live.activity(str(f)) == "▸ shell: ls"


def test_registry_session_with_live_pid_and_subagent(tmp_path):
    proj = tmp_path / "Repo"
    (proj / ".git").mkdir(parents=True)
    tr = tmp_path / "claude" / "projects" / "Repo" / "S1.jsonl"
    jl(tr, [{"type": "user", "cwd": str(proj), "message": {"content": "hello"}}])
    sub = tr.with_suffix("") / "subagents" / "agent-x1.jsonl"
    jl(sub, [{"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": "Read", "input": {"file_path": str(proj / "a.py")}}]}}])
    sub.with_suffix(".meta.json").write_text(json.dumps(
        {"name": "scout1", "description": "find things", "customAgentType": "scout", "model": "sonnet"}))
    old = tr.with_suffix("") / "subagents" / "agent-old.jsonl"
    jl(old, [{"type": "user"}])
    os.utime(old, (time.time() - 3600, time.time() - 3600))
    jl(tmp_path / "claude" / "sessions" / "1.json", [])
    (tmp_path / "claude" / "sessions" / "1.json").write_text(json.dumps(
        {"pid": os.getpid(), "sessionId": "S1", "cwd": str(proj), "name": "LEAD", "status": "busy",
         "kind": "interactive"}))
    (tmp_path / "claude" / "sessions" / "2.json").write_text(json.dumps(
        {"pid": 2 ** 22 + 12345, "sessionId": "DEAD", "cwd": str(proj), "status": "idle"}))
    rr = live.running(sessions.load_sessions(include_hidden=True))
    assert [(r.session_id, r.name, r.status) for r in rr] == [("S1", "LEAD", "busy")]
    [sa] = rr[0].subagents
    assert (sa.name, sa.kind, sa.model, sa.activity) == ("scout1", "scout", "sonnet", "▸ Read: a.py")


def test_codex_child_thread_attaches_to_parent(tmp_path):
    proj = tmp_path / "P"
    (proj / ".git").mkdir(parents=True)
    day = tmp_path / "codex" / "sessions" / "2026" / "09" / "29"
    jl(day / "rollout-p.jsonl", [{"type": "session_meta", "payload": {"id": "P1", "cwd": str(proj)}},
                                 {"type": "event_msg", "payload": {"type": "user_message", "message": "lead"}}])
    jl(day / "rollout-c.jsonl", [{"type": "session_meta", "payload": {
        "id": "C1", "cwd": str(proj), "thread_source": "subagent", "parent_thread_id": "P1"}},
        {"type": "event_msg", "payload": {"type": "user_message", "message": "child task"}}])
    rr = live.running(sessions.load_sessions(include_hidden=True))
    [r] = [r for r in rr if r.cli == "codex"]
    assert r.session_id == "P1" and [s.description for s in r.subagents] == ["child task"]


def test_setup_merge_keeps_user_settings_and_uninstalls_cleanly():
    user = tomlkit.parse(
        '[ui]\nstatus_indicators = "dots"\ntab_bar_right = [{ type = "hostname" }]\n\n'
        '[keys]\nnext_tab = "prefix+m"\n\n[[keys.command]]\nkey = "prefix+alt+g"\ntype = "popup"\n'
        'command = "lazygit"\n')
    before = tomlkit.dumps(user)
    added: dict = {}
    setup.install(user, added)
    setup.install(user, added)  # idempotent
    doc = tomlkit.parse(tomlkit.dumps(user))
    assert doc["ui"]["status_indicators"] == "dots"            # user value kept
    assert doc["keys"]["next_tab"] == ["prefix+m", "ctrl+alt+n"]  # chord added beside it
    cmds = doc["keys"]["command"]
    assert sum(1 for c in cmds if str(c.get("description", "")).startswith("Navigator:")) == len(setup.POPUPS) + len(setup.MENUS) + len(setup.SHELLS) + len(setup.ACTIONS)
    assert any(c["command"] == "lazygit" for c in cmds)
    bar = doc["ui"]["tab_bar_right"]
    assert [e["type"] for e in bar] == ["hostname", "command"]
    setup.uninstall(user, added)
    after = tomlkit.parse(tomlkit.dumps(user))
    assert after["keys"]["next_tab"] == "prefix+m"
    assert [c["command"] for c in after["keys"]["command"]] == ["lazygit"]
    assert [e["type"] for e in after["ui"]["tab_bar_right"]] == ["hostname"]
    assert "sidebar" not in after["ui"]
    assert tomlkit.parse(before)["ui"]["status_indicators"] == after["ui"]["status_indicators"]


def test_unix_style_paths_resolve(tmp_path):
    repo = tmp_path / "r"
    (repo / ".git").mkdir(parents=True)
    wt = repo / ".claude" / "worktrees" / "feat"
    p = projects.resolve(str(wt))
    assert (p.name, p.worktree) == ("r", "feat")
    assert p.wt_path == os.path.normpath(str(wt))


def test_session_name_prefers_user_name_then_provider_title():
    from navigator import model
    r = live.Running(cli="claude", session_id="s", name="QUALITY-FIX", cwd="", status="idle", user_named=True)
    assert model.session_name(r, None, "Some auto title") == "QUALITY-FIX"
    r.user_named = False  # derived name like "mauri-b6": the session title is more telling
    s = sessions.Session("claude", "s", "", "Ledger rework", "", "", 0, "", named=True)
    assert model.session_name(r, s, "term title") == "Ledger rework"
    assert model.session_name(None, None, "term title") == "term title"
    codex = live.Running(cli="codex", session_id="c", name="Named thread", cwd="", status="active")
    assert model.session_name(codex, None, "") == "Named thread"


def test_external_status_mapping_covers_shell():
    from navigator import model
    assert model.EXTERNAL_STATUS["shell"] == "working"
    assert model.EXTERNAL_STATUS["idle"] == "idle"


def test_pane_neighbor_by_geometry():
    from navigator import panes
    lay = panes.TabLayout("t", "w", (100, 40), False, [
        panes.PaneBox("a", 0, 0, 50, 40, True, "a"),
        panes.PaneBox("b", 50, 0, 50, 20, False, "b"),
        panes.PaneBox("c", 50, 20, 50, 20, False, "c"),
    ])
    assert panes.neighbor(lay, "a", "right") in ("b", "c")
    assert panes.neighbor(lay, "b", "down") == "c"
    assert panes.neighbor(lay, "c", "up") == "b"
    assert panes.neighbor(lay, "b", "left") == "a"
    assert panes.neighbor(lay, "a", "left") is None


def test_presets_are_valid_bsp_trees():
    from navigator import panes

    def leaves(n):
        return 1 if n["type"] == "pane" else leaves(n["first"]) + leaves(n["second"])
    counts = {name: leaves(fn("/x")) for name, fn in panes.PRESETS.items()}
    assert counts == {"2 columns": 2, "3 columns": 3, "2 rows": 2, "2×2 grid": 4, "main + 2 stacked": 3}


def test_mirror_feed_reads_claude_and_codex(tmp_path):
    from navigator import mirror
    f = tmp_path / "c.jsonl"
    jl(f, [
        {"type": "user", "message": {"content": "please fix the ledger"}},
        {"type": "user", "message": {"content": "<command-name>/model</command-name>"}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "On it."},
                                                       {"type": "tool_use", "name": "Edit", "input": {"file_path": "/r/ledger.py"}}]}},
        {"type": "event_msg", "payload": {"type": "user_message", "message": "codex ask"}},
    ])
    lines = [t.plain for t in mirror.feed(str(f))]
    assert lines == ["👤 please fix the ledger", "💬 On it.", "▸ Edit: ledger.py", "👤 codex ask"]


def test_history_is_mru_and_deduplicated():
    from navigator import history
    for p in ("w1:p1", "w2:p1", "w1:p1", "w3:p2"):
        history.record(p)
    assert [e["pane_id"] for e in history.load()] == ["w3:p2", "w1:p1", "w2:p1"]
    assert [e["pane_id"] for e in history.recent({"w1:p1", "w2:p1"})] == ["w1:p1", "w2:p1"]


def test_history_reads_event_json(monkeypatch):
    from navigator import history
    monkeypatch.setenv("HERDR_PLUGIN_EVENT_JSON", json.dumps({"type": "pane.focused", "data": {"pane_id": "w9:p4"}}))
    history.record()
    assert history.load()[0]["pane_id"] == "w9:p4"


def test_attention_queue_blocked_first_then_oldest():
    from navigator import attention
    snap = {"agents": [
        {"pane_id": "a", "agent_status": "done", "state_change_seq": 1},
        {"pane_id": "b", "agent_status": "blocked", "state_change_seq": 9},
        {"pane_id": "c", "agent_status": "working", "state_change_seq": 0},
        {"pane_id": "d", "agent_status": "blocked", "state_change_seq": 3},
    ]}
    assert [a["pane_id"] for a in attention.queue(snap)] == ["d", "b", "a"]


def test_drop_zones():
    from navigator import panes
    assert panes.zone(0.05, 0.5) == "left"
    assert panes.zone(0.95, 0.5) == "right"
    assert panes.zone(0.5, 0.05) == "up"
    assert panes.zone(0.5, 0.95) == "down"
    assert panes.zone(0.5, 0.5) == "center"


def test_layout_roundtrip_keeps_shape_and_agents():
    from navigator import layouts
    saved = {"type": "split", "direction": "right", "ratio": 0.6,
             "first": {"type": "pane", "cwd": "/r", "agent": {"cli": "claude", "session": "S", "name": "LEAD"}},
             "second": {"type": "pane", "cwd": "/r/wt", "label": "tests"}}
    applied = layouts._for_apply(saved)
    assert applied["ratio"] == 0.6 and "agent" not in applied["first"]
    assert applied["second"]["label"] == "tests"
    assert [l.get("agent", {}).get("name") for l in layouts._leaves(saved)] == ["LEAD", None]


def test_sidebar_width_edits_config_and_rolls_back_on_refusal(tmp_path, monkeypatch):
    from navigator import uiwidth
    cfg = tmp_path / "config.toml"
    cfg.write_text('[ui]\nsidebar_width = 30\nsidebar_max_width = 36\n# keep me\n', encoding="utf-8")
    monkeypatch.setattr(uiwidth, "herdr_config_path", lambda: cfg)

    class R:
        def __init__(self, out):
            self.stdout, self.stderr = out, ""
    calls = []
    monkeypatch.setattr(uiwidth.subprocess, "run",
                        lambda args, **kw: calls.append(args) or R('{"status":"applied"}'))
    assert uiwidth.set_width("+12") == 42
    doc = tomlkit.parse(cfg.read_text(encoding="utf-8"))
    assert doc["ui"]["sidebar_width"] == 42 and doc["ui"]["sidebar_max_width"] == 42
    assert "# keep me" in cfg.read_text(encoding="utf-8")
    assert uiwidth.set_width("-100") == uiwidth.LOW
    monkeypatch.setattr(uiwidth.subprocess, "run", lambda args, **kw: R('{"error":"bad"}'))
    before = cfg.read_text(encoding="utf-8")
    with pytest.raises(RuntimeError):
        uiwidth.set_width("+6")
    assert cfg.read_text(encoding="utf-8") == before


@pytest.mark.parametrize("kind,n", [(k, n) for k in ("columns", "rows", "grid", "main") for n in (2, 3, 4, 5)])
def test_arrange_shapes_have_one_leaf_per_pane(kind, n):
    from navigator import arrange

    def leaves(t):
        return [t["i"]] if t["type"] == "pane" else leaves(t["first"]) + leaves(t["second"])
    tree = arrange.shape(kind, n)
    assert sorted(leaves(tree)) == list(range(n))


def test_arrange_move_plan_builds_grid():
    from navigator import arrange
    plan = []
    arrange._moves(arrange.shape("grid", 4), plan)
    # 4 panes, 3 moves; every moved pane is placed next to an already-placed anchor
    placed = {0}
    for moving, anchor, _ in plan:
        assert anchor in placed and moving not in placed
        placed.add(moving)
    assert placed == {0, 1, 2, 3}


def test_columns_are_equal_thirds():
    from navigator import arrange
    ratios = []
    arrange._paths(arrange.shape("columns", 3), [], ratios)
    assert [round(r, 3) for _, r in ratios] == [0.333, 0.5]


def test_session_lines_nest_sessions_under_their_space():
    from navigator import model, sync
    p = projects.Project("/r", "R")

    def ag(name, status, pane="p1"):
        return model.Agent("claude", status, p, name=name, pane_id=pane)
    # a second tab's session shows under the primary Space, urgent first, tree-drawn
    lines = sync.session_lines("AlgoTrader", [ag("ZED", "idle"), ag("STORAGE", "reply")])
    assert lines == ["├─ ? STORAGE", "└─ ○ ZED"]
    # a worktree Space already named after its only session repeats nothing
    assert sync.session_lines("QUALITY-FIX", [ag("QUALITY-FIX", "idle")]) == []
    # sessions in other windows are marked, and long lists end in "+N more"
    assert sync.session_lines("x", [ag("OUT", "idle", pane="")]) == ["└─ ↗ OUT"]
    many = sync.session_lines("x", [ag(f"S{i}", "idle") for i in range(12)])
    assert len(many) == sync.SESSION_ROWS and many[-1] == "└─ +5 more"


def test_sidebar_rows_fit_herdr_limits():
    assert len(setup.SPACE_ROWS) <= 16 and all(len(r) <= 16 for r in setup.SPACE_ROWS)
    assert sum("$s" in str(r) for r in setup.SPACE_ROWS) == 8


def test_error_watch_sees_only_new_failures():
    from navigator import watch
    before = ["$ pytest", "collected 3 items", "FAILED test_old - boom", "1 failed"]
    # the old failure scrolled up; only what came after the last lines we saw counts
    now = before[1:] + ["$ pytest", "3 passed"]
    assert watch.failures(watch.new_lines(before, now)) == []
    now2 = now + ["Traceback (most recent call last):", "ValueError: bad", "npm ERR! code 1"]
    got = watch.failures(watch.new_lines(now, now2))
    assert got == ["Traceback (most recent call last):", "ValueError: bad", "npm ERR! code 1"]
    assert watch.new_lines([], ["FAILED x"]) == []          # the first read is the baseline
    assert watch.failures(["all good", "0 errors"]) == []


def test_manifest_has_worktree_events_and_new_here_action():
    s = (setup.ROOT / "herdr-plugin.toml").read_text(encoding="utf-8")
    doc = tomlkit.parse(s)
    ons = {e["on"] for e in doc["events"]}
    assert {"worktree.created", "worktree.removed", "worktree.opened"} <= ons
    assert any(a["id"] == "new-here" for a in doc["actions"])


def test_agent_panel_tree_groups_by_project_most_urgent_first():
    from navigator import model, sync
    a_root, b_root = projects.Project("/a", "Alpha"), projects.Project("/b", "Beta")
    wt = projects.Project("/b", "Beta", "lead-3", "/b", "/b/.wt/lead-3")

    def ag(name, status, p, pane):
        return model.Agent("claude", status, p, name=name, pane_id=pane)
    agents = [ag("A1", "idle", a_root, "p1"), ag("A2", "working", a_root, "p4"), ag("B1", "idle", b_root, "p2"),
              ag("B2", "reply", wt, "p3"), ag("OUT", "blocked", a_root, "")]   # not in herdr: not in its panel
    rows = [(x[0].display,) + tuple(x[1:]) for x in sync.agent_tree(agents)]
    assert [r[0] for r in rows] == ["A2", "A1", "B2", "B1"]   # Alpha first: it holds the agent that runs
    assert rows[0][2] == "▾ Alpha" and rows[1][2] == "" and rows[2][2] == "▾ Beta"
    assert rows[0][6] == "" and rows[2][6] == "?1" and rows[1][6] == ""  # working is the pulse, idle not counted
    # a quiet caption over each band, carried by its first agent; its sessions an indented list of
    # bare names (the state is a mark at the row's end), padded to the longest so the bars line up
    P = sync.PAD
    assert rows[0][4] == "working 1" and rows[0][3] == P * 2 + "◐ A2"
    assert rows[1][4] == P * 2 + "idle 1" and rows[1][3] == P * 2 + "○ A1"
    assert rows[2][4] == "needs you 1" and rows[2][3] == P * 2 + "? B2"
    assert rows[3][4] == P * 2 + "idle 1" and rows[3][3] == P * 2 + "○ B1"
    assert [r[1] for r in rows] == ["0000", "0001", "0002", "0003"]
    assert all(ch not in "".join(r[2] + r[3] + r[4] for r in rows) for ch in "⏳✔⚠⎇")   # no wide glyphs
    # folded: only who needs you stays, else the first agent carries the heading
    f = {r[0]: r for r in [(x[0].display,) + tuple(x[1:]) for x in sync.agent_tree(agents, {"/b": True, "/a": True})]}
    assert not f["B2"][5] and f["B1"][5] and f["B2"][2] == "▸ Beta" and f["B2"][6] == "?1  +1 folded"
    assert f["B2"][3] == sync.PAD * 2 + "? B2" and f["B2"][4] == "needs you 1"   # one band: its label still shows
    assert not f["A2"][5] and f["A1"][5] and f["A2"][2].startswith("▸ Alpha")


def test_agent_panel_one_band_still_shows_its_label():
    from navigator import model, sync
    p = projects.Project("/a", "Alpha")
    agents = [model.Agent("claude", st, p, name=n, pane_id=n) for n, st in (("X", "idle"), ("Y", "inactive"))]
    rows = sync.agent_tree(agents)
    assert [r[4] for r in rows] == ["idle 2", ""]   # a lone working session still says working
    assert rows[0][3] == sync.PAD * 2 + "○ X" and rows[1][3] == sync.PAD * 4 + "◌ Y"


def test_agent_panel_names_padded_so_bars_line_up_and_state_marks_at_the_end():
    from navigator import model, sync
    p = projects.Project("/a", "Alpha")
    agents = [model.Agent("claude", st, p, name=n, pane_id=n) for n, st in (("LONG-NAME", "working"), ("S", "idle"))]
    lines = [r[3] for r in sync.agent_tree(agents)]
    assert len(lines[0]) == len(lines[1])   # both are 2nd rows of their entry: herdr indents both alike
    marks = {st: (sync.state_mark(a), sync.row_pulse(a)) for a, st in
             ((model.Agent("claude", st, p), st) for st in ("working", "blocked", "reply", "done", "idle", "inactive"))}
    assert marks == {"working": ("", sync.PULSE), "blocked": ("!", ""), "reply": ("!", ""), "done": ("✓", ""),
                     "idle": ("", ""), "inactive": ("", "")}
    assert "spulse" in sync.PULSE_TOKENS   # a working row's dot breathes like its project's


def test_agent_rows_carry_bg_work_in_its_own_column():
    from navigator import model, sync
    p = projects.Project("/a", "Alpha")
    agents = [model.Agent("claude", "working", p, name="LONG-NAME", pane_id="a", jobs=12),
              model.Agent("claude", "working", p, name="S", pane_id="b", jobs=1),
              model.Agent("claude", "idle", p, name="IDLE", pane_id="c")]
    # a band's first row is its entry's 2nd row (herdr indents it 2); the others carry those 2 themselves
    lines = [r[3] for r in sync.agent_tree(agents)]
    assert len(lines[0]) + 2 == len(lines[1]) and len(lines[0]) == len(lines[2])
    assert "↳12" in lines[0] and "↳1" in lines[1] and "↳" not in lines[2]


def test_palette_follows_herdrs_theme():
    assert set(setup.PALETTES["catppuccin"]) == set(setup.DEFAULT_PALETTE) == {"accent", "bg"}
    assert setup.GRP_TOKEN["fg"] == setup.PALETTE["accent"] and setup.TREE["fg"] == setup.MUTED   # only headings


def test_rank_puts_running_then_needs_you_then_most_recent():
    from navigator import model
    p = projects.Project("/r", "R")
    ag = lambda n, st, seq, pane="p": model.Agent("claude", st, p, name=n, pane_id=pane, seq=seq)  # noqa: E731
    xs = [ag("old-idle", "idle", 3), ag("new-idle", "idle", 9), ag("run", "working", 1), ag("ask", "blocked", 2),
          ag("out", "idle", 99, pane="")]
    assert [a.name for a in sorted(xs, key=model.rank)] == ["run", "ask", "new-idle", "old-idle", "out"]


def test_folded_space_keeps_only_who_needs_you():
    from navigator import model, sync
    p = projects.Project("/r", "R")
    ag = lambda n, st: model.Agent("claude", st, p, name=n, pane_id="p")  # noqa: E731
    lines = sync.session_lines("R", [ag("A", "idle"), ag("B", "reply"), ag("C", "working")], folded=True)
    assert lines == ["├─ ? B", "└─ +2 folded"]


def test_space_order_moves_repo_blocks_and_keeps_worktrees_under_their_repo():
    from types import SimpleNamespace as NS
    from navigator import model, sync
    a, b = projects.Project("/a", "A"), projects.Project("/b", "B")
    bw = projects.Project("/b", "B", "x", "/b", "/b/.wt/x")
    ws = [NS(id="w1", number=1, project=a, linked_worktree=False),
          NS(id="w2", number=2, project=b, linked_worktree=False),
          NS(id="w3", number=3, project=bw, linked_worktree=True),
          NS(id="w4", number=4, project=projects.Project("/b", "B", "y", "/b", "/b/.wt/y"), linked_worktree=True)]
    agents = [model.Agent("claude", "idle", a, pane_id="w1:p", workspace_id="w1", seq=5),
              model.Agent("claude", "idle", bw, pane_id="w3:p", workspace_id="w3", seq=1),
              model.Agent("claude", "blocked", bw, pane_id="w4:p", workspace_id="w4", seq=2)]
    world = NS(workspaces=ws, agents=agents)
    # B needs you (w4), so its block leads; its own Space first, then w4 before the idle w3
    assert sync.space_order(world) == ["w2", "w4", "w3", "w1"]
    moved = []
    sync.herdr.request, real = (lambda m, p, **k: moved.append((p["workspace_id"], p["insert_index"]))), \
        sync.herdr.request
    try:
        assert sync._sort_spaces(world) == len(moved) and moved[0] == ("w2", 0)
    finally:
        sync.herdr.request = real


def test_bursts_of_sync_hooks_coalesce(tmp_path, monkeypatch):
    from navigator import sync
    monkeypatch.setenv("HERDR_PLUGIN_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(sync.settings, "state_dir", lambda: tmp_path)
    runs = []
    monkeypatch.setattr(sync, "sync", lambda force=False: runs.append(force))
    (tmp_path / "sync.lock").write_text("1")          # another hook is syncing right now
    sync.coalesced()
    assert runs == [] and (tmp_path / "sync.again").exists()
    (tmp_path / "sync.lock").unlink()                  # it finished; the next hook syncs
    sync.coalesced(force=True)
    assert runs == [True] and not (tmp_path / "sync.lock").exists() and not (tmp_path / "sync.again").exists()
    old = time.time() - sync.LOCK_STALE - 5            # a lock left by a crashed sync expires
    (tmp_path / "sync.lock").write_text("1")
    os.utime(tmp_path / "sync.lock", (old, old))
    sync.coalesced()
    assert runs == [True, False]


def test_font_size_writes_windows_terminal_defaults_with_a_backup(tmp_path, monkeypatch):
    from navigator import termfont
    f = tmp_path / "settings.json"
    f.write_text(json.dumps({"profiles": {"defaults": {}, "list": [{"name": "x", "font": {"size": 10}}, {"name": "y"}]}}))
    monkeypatch.setattr(termfont, "settings_file", lambda: f)
    assert termfont.get() == termfont.DEFAULT
    assert "14" in termfont.set_size(14)
    d = json.loads(f.read_text())
    assert d["profiles"]["defaults"]["font"]["size"] == 14 and d["profiles"]["list"][0]["font"]["size"] == 14
    assert "font" not in d["profiles"]["list"][1] and (tmp_path / "settings.json.navigator-backup").exists()
    termfont.set_size(99)
    assert termfont.get() == termfont.HIGH


def test_state_json_never_reads_a_broken_file_as_empty_silently(tmp_path):
    from navigator import jsonfile
    f = tmp_path / "startup.json"
    jsonfile.write(f, {"sessions": {"claude:1": {"tick": True}}}, indent=1)
    assert jsonfile.read(f, {})["sessions"]["claude:1"]["tick"] is True
    f.write_text('{"sessions": {"claude:1": {"ti', encoding="utf-8")   # caught mid-write, for good
    assert jsonfile.read(f, {}) == {}
    kept = list(tmp_path.glob("startup.json.unreadable-*"))
    assert kept and kept[0].read_text(encoding="utf-8").startswith('{"sessions"')   # nothing lost
    assert jsonfile.read(tmp_path / "missing.json", None) is None
    assert not list(tmp_path.glob("*.tmp"))   # no temp files left behind


def test_daemon_heartbeat_lock_and_event_routing(tmp_path, monkeypatch):
    from navigator import daemon, hook, jsonfile
    monkeypatch.setattr(daemon.settings, "state_dir", lambda: tmp_path)
    monkeypatch.setenv("HERDR_PLUGIN_STATE_DIR", str(tmp_path))
    assert not daemon.alive() and not hook._alive() and not daemon.poke()
    jsonfile.write(tmp_path / "daemon.json", {"pid": 1, "at": time.time()})
    assert daemon.alive() and hook._alive() and daemon.poke() and (tmp_path / "daemon.poke").exists()
    jsonfile.write(tmp_path / "daemon.json", {"pid": 1, "at": time.time() - daemon.STALE - 1})
    assert not daemon.alive() and not hook._alive()
    spawned = []
    monkeypatch.setattr(daemon.subprocess, "Popen", lambda *a, **k: spawned.append(a))
    assert not daemon.start() and not spawned  # never from a test: it would outlive it on a temp dir
    held = daemon._lock()                      # one daemon per server: a second lock fails
    assert held is not None and daemon._lock() is None
    held.close()
    again = daemon._lock()
    assert again is not None
    again.close()
    d = daemon.Daemon()
    d.want_sync = d.want_status = False
    d.on_event("workspace_focused")            # herdr names events with underscores
    assert d.want_status and not d.want_sync and not d.resubscribe.is_set()
    d.on_event("pane_agent_status_changed")
    assert d.want_sync
    d.on_event("pane_created")                 # a new pane: subscribe to its agent state too
    assert d.resubscribe.is_set()


def test_compact_sends_saved_instructions_only_where_the_cli_takes_them(monkeypatch):
    from navigator import compact
    from types import SimpleNamespace
    fake = SimpleNamespace(compact={"instructions": "Keep the state,\n  findings and   next steps."})
    monkeypatch.setattr(compact, "settings", SimpleNamespace(load=lambda: fake))
    assert compact.command("claude") == "/compact Keep the state, findings and next steps."   # one line
    assert compact.command("codex") == "/compact"
    sent, notes = [], []

    def run(*args, **kw):
        (sent if args[:2] == ("agent", "prompt") else notes).append(args)
        return {}
    monkeypatch.setattr(compact.herdr, "run", run)
    monkeypatch.setattr(compact.herdr, "snapshot", lambda: {"focused_pane_id": "w1:p2", "agents": [
        {"pane_id": "w1:p2", "agent": "claude", "terminal_title_stripped": "LEAD"}]})
    monkeypatch.delenv("HERDR_PANE_ID", raising=False)
    monkeypatch.delenv("HERDR_WORKSPACE_ID", raising=False)   # tests may run inside a herdr pane
    monkeypatch.setenv("HERDR_PLUGIN_CONTEXT_JSON", "{}")
    compact.main()                                   # the key binding: the focused agent pane
    assert sent == [("agent", "prompt", "w1:p2", "/compact Keep the state, findings and next steps.")]
    assert "LEAD" in notes[-1][2]
    monkeypatch.setenv("HERDR_PANE_ID", "w9:p9")     # a pane with no agent: a hint, nothing sent
    compact.main()
    assert len(sent) == 1 and "Nothing to compact" in notes[-1][2]


def test_right_click_compact_on_a_space_never_picks_another_spaces_pane(monkeypatch):
    from types import SimpleNamespace
    from navigator import compact
    fake = SimpleNamespace(compact={"instructions": "keep it"})
    monkeypatch.setattr(compact, "settings", SimpleNamespace(load=lambda: fake))
    monkeypatch.setattr(compact, "_note_context", lambda ctx: None)
    sent, notes = [], []
    monkeypatch.setattr(compact.herdr, "run", lambda *a, **k: (sent if a[:2] == ("agent", "prompt") else notes).append(a))
    agents = [{"pane_id": "w1:p1", "workspace_id": "w1", "agent": "claude"},
              {"pane_id": "w2:p1", "workspace_id": "w2", "agent": "codex"},
              {"pane_id": "w3:p1", "workspace_id": "w3", "agent": "claude"},
              {"pane_id": "w3:p2", "workspace_id": "w3", "agent": "claude"}]
    monkeypatch.setattr(compact.herdr, "snapshot", lambda: {"agents": agents, "focused_pane_id": "w1:p1"})
    monkeypatch.setenv("HERDR_PLUGIN_CONTEXT_JSON", "{}")
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w2")
    monkeypatch.setenv("HERDR_PANE_ID", "w1:p1")           # the globally focused pane, in another Space
    compact.main()
    assert sent == [("agent", "prompt", "w2:p1", "/compact")]   # w2's own (codex: plain) agent
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w3")
    monkeypatch.setenv("HERDR_PANE_ID", "w3:p9")           # a shell pane; two agents in the Space
    compact.main()
    assert len(sent) == 1 and "2 agents" in notes[-1][2]


def test_pane_menu_actions_map_to_herdr_operations(monkeypatch):
    from navigator import paneact
    calls = []
    monkeypatch.setattr(paneact, "target", lambda: ("w1:p2", "w1:t1"))
    monkeypatch.setattr(paneact.panes, "swap", lambda p, d: calls.append(("swap", p, d)) or "ok")
    monkeypatch.setattr(paneact.panes, "equalize", lambda t: calls.append(("even", t)) or "ok")
    monkeypatch.setattr(paneact.panes, "to_new_tab", lambda p: calls.append(("newtab", p)) or "ok")
    monkeypatch.setattr(paneact.herdr, "run", lambda *a, **k: calls.append(a) or {})
    monkeypatch.setattr("navigator.compact._note_context", lambda ctx: None)
    for op in ("move-left", "move-right", "move-up", "move-down", "even", "newtab", "arrange"):
        paneact.run(op)
    assert calls[:6] == [("swap", "w1:p2", "left"), ("swap", "w1:p2", "right"), ("swap", "w1:p2", "up"),
                         ("swap", "w1:p2", "down"), ("even", "w1:t1"), ("newtab", "w1:p2")]
    assert "NAV_PANE=w1:p2" in calls[6] and "NAV_TAB=panes" in calls[6]


def test_pane_menu_split_and_zoom_and_popup_target(monkeypatch):
    from navigator import paneact
    calls = []
    monkeypatch.setattr(paneact, "target", lambda: ("w1:p2", "w1:t1"))
    monkeypatch.setattr(paneact.panes, "split", lambda p, d: calls.append(("split", p, d)) or "ok")
    monkeypatch.setattr(paneact.panes, "zoom", lambda p: calls.append(("zoom", p)) or "ok")
    monkeypatch.setattr("navigator.compact._note_context", lambda ctx: None)
    for op in ("split-right", "split-down", "zoom"):
        paneact.run(op)
    assert calls == [("split", "w1:p2", "right"), ("split", "w1:p2", "down"), ("zoom", "w1:p2")]


def test_pane_menu_is_bound_and_lists_every_entry():
    from navigator import panemenu
    ops = [op for op, _ in panemenu.ENTRIES if op]
    assert {"compact", "split-right", "split-down", "zoom", "move-left", "even", "newtab", "arrange",
            "new-here", "fold"} <= set(ops)
    keys, mod, width, height, _ = setup.MENUS[0]
    assert mod == "panemenu" and "f5" in keys and height >= len(panemenu.ENTRIES) + 4


def test_tree_rows_use_one_style_for_every_branch():
    from navigator import sync
    # every connector (├─ └─ │) must look the same: no per-state colour, weight or dim on tree tokens
    tree = [c for row in setup.AGENT_ROWS + setup.SPACE_ROWS for c in row
            if isinstance(c, dict) and c.get("token") in ("$line", "$lane", *[f"$s{i}" for i in range(1, 9)])]
    assert len(tree) == 9 and all(c == {"token": c["token"], **setup.TREE} for c in tree)   # rows: one colour


def test_bands_have_distinct_colours_and_rows_no_status_word():
    from navigator import sync
    # quiet grey captions; the state marks carry the colour, and green is done's alone (a roomy bar is grey)
    assert set(setup.BAND_TOKEN) == {"token", "fg"}   # one quiet colour, no per-state rules
    mark = {r["contains"]: r["fg"] for r in setup.MARK_TOKEN["rules"]}
    assert set(mark) == set(sync.STATE_MARK.values())
    assert mark["✓"] not in {r["fg"] for r in setup.CTX_TOKEN("$ctx")["rules"]}
    assert setup.CTX_TOKEN("$ctx")["fg"] == setup.QUIET
    assert setup.AGENT_ROWS[-1][-1]["token"] == "$spulse"   # last: its frames change width


def test_done_has_its_own_band_and_inactive_joins_idle():
    from navigator import model, sync
    p = projects.Project("/a", "Alpha")
    agents = [model.Agent("claude", st, p, name=n, pane_id=n)
              for n, st in (("W", "working"), ("Q", "blocked"), ("D", "done"), ("I", "idle"), ("Z", "inactive"))]
    bands = [r[4].replace(sync.PAD, "") for r in sync.agent_tree(agents) if r[4]]
    assert bands == ["working 1", "needs you 1", "done 1", "idle 2"]


def _notice(tid, status):
    return {"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-10-09T10:05:00Z",
            "content": f"<task-notification>\n<task-id>{tid}</task-id>\n<tool-use-id>t</tool-use-id>\n"
                       f"<status>{status}</status>\n<summary>x</summary>\n</task-notification>"}


def test_background_jobs_and_agents_counted_until_their_notification(tmp_path):
    tr = tmp_path / "S.jsonl"
    at = "2026-10-09T10:00:00Z"
    jl(tr, [{"type": "user", "timestamp": at, "toolUseResult": {"stdout": "", "backgroundTaskId": "b1"}},
            {"type": "user", "timestamp": at, "toolUseResult": {"backgroundTaskId": "b2"}},
            {"type": "user", "timestamp": at, "toolUseResult": {
                "isAsync": True, "status": "async_launched", "agentId": "a1"}},
            # a tool result that merely quotes a notification ends nothing
            {"type": "user", "timestamp": at, "toolUseResult": {"stdout": "<task-id>b2</task-id> <status>completed</status>"}},
            _notice("b1", "running")])
    b = live.background(str(tr))
    assert (b.jobs, b.agents) == (2, {"a1"})
    with open(tr, "a", encoding="utf-8") as f:  # appended: only the new lines are read
        f.write(json.dumps(_notice("b1", "completed")) + "\n" + json.dumps(_notice("a1", "killed")) + "\n")
        f.write('{"type": "queue-operation", "operation": "enqueue", "content": "<task-notification><task-id>b2')
    b = live.background(str(tr))
    assert (b.jobs, b.agents) == (1, set())  # the half-written line waits
    with open(tr, "a", encoding="utf-8") as f:
        f.write('</task-id><status>failed</status></task-notification>"}\n')
    assert live.background(str(tr)) == live.Background()
    # jobs from before the process started died with it
    jl(tmp_path / "T.jsonl", [{"type": "user", "timestamp": at, "toolUseResult": {"backgroundTaskId": "old"}}])
    assert live.background(str(tmp_path / "T.jsonl"), since=live._epoch("2026-10-09T11:00:00Z")) == live.Background()


def test_quiet_background_subagent_still_listed(tmp_path):
    tr = tmp_path / "S.jsonl"
    jl(tr, [{"type": "user"}])
    quiet = tr.with_suffix("") / "subagents" / "agent-a1.jsonl"
    jl(quiet, [{"type": "user"}])
    os.utime(quiet, (time.time() - 3600, time.time() - 3600))
    assert live.claude_subagents(str(tr), time.time()) == []
    assert [s.name for s in live.claude_subagents(str(tr), time.time(), {"a1"})] == ["a1"]


def test_work_mark_counts_all_background_work():
    from types import SimpleNamespace as NS
    from navigator import model, sync
    p = projects.Project("/r", "R")
    a = model.Agent("claude", "working", p, name="LEAD", pane_id="p1", jobs=3,
                    subagents=[NS(name="s")] * 2)
    assert sync.work_mark(a) == "↳5"
    assert sync.work_mark(model.Agent("claude", "idle", p, name="B", pane_id="p2")) == ""
    rows = sync.session_rows("x", [a, model.Agent("claude", "idle", p, name="B", pane_id="p2")])
    assert rows == [("├─ ◐ LEAD", "↳5"), ("└─ ○ B", "")]  # ↳ on each session's own Spaces row


def test_a_done_claude_pane_turns_working_when_claude_is_busy_again(tmp_path, monkeypatch):
    from navigator import model
    tr = tmp_path / "claude" / "projects" / "Repo" / "S1.jsonl"
    jl(tr, [{"type": "user", "timestamp": "2026-10-09T10:00:00Z", "message": {"content": "hi"}}])
    (tmp_path / "claude" / "sessions").mkdir(parents=True)
    reg = tmp_path / "claude" / "sessions" / "1.json"
    pane = {"pane_id": "p1", "agent": "claude", "agent_status": "done", "cwd": str(tmp_path), "workspace_id": "w1",
            "tab_id": "t1", "agent_session": {"kind": "id", "value": "S1"}}
    monkeypatch.setattr(model, "live_state", lambda: ([], [pane], {}, ""))

    def status(reg_status):
        reg.write_text(json.dumps({"pid": os.getpid(), "sessionId": "S1", "cwd": str(tmp_path),
                                   "kind": "interactive", "status": reg_status}))
        model.forget_sessions()
        return [a.status for v in model.build().projects for a in v.agents if a.pane_id == "p1"]

    assert status("idle") == ["done"]      # finished and unseen stays done
    assert status("busy") == ["working"]   # worked on again: no click needed


def test_work_counts_follow_jobs_for_the_daemon(tmp_path):
    tr = tmp_path / "claude" / "projects" / "Repo" / "S1.jsonl"
    jl(tr, [{"type": "user", "timestamp": "2026-10-09T10:00:00Z", "toolUseResult": {"backgroundTaskId": "b1"}}])
    (tmp_path / "claude" / "sessions").mkdir(parents=True)
    (tmp_path / "claude" / "sessions" / "1.json").write_text(json.dumps(
        {"pid": os.getpid(), "sessionId": "S1", "cwd": str(tmp_path), "kind": "interactive"}))
    assert live.work_counts(time.time()) == [("S1", 0, 0, 1, False)]
    with open(tr, "a", encoding="utf-8") as f:
        f.write(json.dumps(_notice("b1", "completed")) + "\n")
    assert live.work_counts(time.time()) == [("S1", 0, 0, 0, False)]
    (tmp_path / "claude" / "sessions" / "1.json").write_text(json.dumps(
        {"pid": os.getpid(), "sessionId": "S1", "cwd": str(tmp_path), "kind": "interactive", "status": "busy"}))
    assert live.work_counts(time.time()) == [("S1", 0, 0, 0, True)]  # a busy/idle flip is a change the daemon syncs on


def test_dynamic_workflow_and_its_agents_counted(tmp_path):
    from navigator import model, sync
    tr = tmp_path / "S.jsonl"
    jl(tr, [{"type": "user", "timestamp": "2026-10-09T10:00:00Z", "toolUseResult": {
        "status": "async_launched", "taskId": "w1", "taskType": "local_workflow", "runId": "wf_1"}}])
    run = tr.with_suffix("") / "subagents" / "workflows" / "wf_1"
    jl(run / "agent-x.jsonl", [{"type": "user"}])
    jl(run / "journal.jsonl", [{"x": 1}])
    b = live.background(str(tr))
    assert (b.jobs, b.agents, b.runs) == (0, set(), {"wf_1"})
    subs = live.claude_subagents(str(tr), time.time(), b.agents, b.runs)
    assert [(s.name, s.workflow) for s in subs] == [("x", "wf_1")]
    a = model.Agent("claude", "working", projects.Project("/r", "R"), name="L", pane_id="p",
                    workflows=1, subagents=subs)
    assert sync.work_mark(a) == "↳1"  # a workflow is one background task; its agents are not counted again
    a.jobs = 2
    assert sync.work_mark(a) == "↳3"
    assert live._workflow_of(run / "agent-x.jsonl") == "wf_1"
    assert live._workflow_of(tr.with_suffix("") / "subagents" / "agent-y.jsonl") == ""
    with open(tr, "a", encoding="utf-8") as f:
        f.write(json.dumps(_notice("w1", "completed")) + "\n")
    assert live.background(str(tr)).runs == set()


def test_workflow_counts_once_whatever_runs_inside_it(tmp_path):
    """A workflow's agents launch shells and background agents of their own (sidechain records in
    their transcripts): the session still counts one workflow, and nothing else."""
    tr = tmp_path / "S.jsonl"
    jl(tr, [{"type": "user", "timestamp": "2026-10-09T10:00:00Z", "toolUseResult": {
        "status": "async_launched", "taskId": "w1", "taskType": "local_workflow", "runId": "wf_1"}},
        {"type": "user", "isSidechain": True, "timestamp": "2026-10-09T10:01:00Z",
         "toolUseResult": {"backgroundTaskId": "b9"}},
        {"type": "user", "isSidechain": True, "timestamp": "2026-10-09T10:01:00Z",
         "toolUseResult": {"status": "async_launched", "agentId": "a9"}}])
    run = tr.with_suffix("") / "subagents" / "workflows" / "wf_1"
    for n in range(4):
        jl(run / f"agent-x{n}.jsonl", [{"type": "user"}])
    b = live.background(str(tr))
    assert (b.jobs, b.agents, b.runs) == (0, set(), {"wf_1"})
    from navigator import model, sync
    a = model.Agent("claude", "working", projects.Project("/r", "R"), name="L", pane_id="p", workflows=1,
                    subagents=live.claude_subagents(str(tr), time.time(), b.agents, b.runs))
    assert sync.work_mark(a) == "↳1"


def test_a_long_transcripts_old_workflow_still_counts(tmp_path, monkeypatch):
    """The first look reads the whole transcript: a workflow launched long before still runs."""
    tr = tmp_path / "S.jsonl"
    jl(tr, [{"type": "user", "timestamp": "2026-10-09T10:00:00Z", "toolUseResult": {
        "status": "async_launched", "taskId": "w1", "taskType": "local_workflow", "runId": "wf_1"}}]
       + [{"type": "assistant", "pad": "x" * 1000}] * 50)
    monkeypatch.setattr(live, "_BG", {})
    assert live.background(str(tr)).runs == {"wf_1"}


def test_stopped_workflow_no_longer_counted(tmp_path):
    tr = tmp_path / "S.jsonl"
    launch = lambda tid, run: {"type": "user", "timestamp": "2026-10-09T10:00:00Z", "toolUseResult": {
        "status": "async_launched", "taskId": tid, "taskType": "local_workflow", "runId": run}}
    jl(tr, [launch("w1", "wf_1"), {"type": "user", "toolUseResult": {  # TaskStop sends no completion notice
        "message": "Successfully stopped task: w1 (plan)", "task_id": "w1", "task_type": "local_workflow"}},
        launch("w2", "wf_2")])
    assert live.background(str(tr)).runs == {"wf_2"}


def test_working_session_pulses_and_working_project_heading_glows(tmp_path, monkeypatch):
    from navigator import model, setup, sync
    monkeypatch.setattr(sync.settings, "state_dir", lambda: tmp_path)
    monkeypatch.setattr(sync, "_PULSE", {"mtime": 0.0, "targets": [], "glows": {}, "frame": 0})
    calls = []
    monkeypatch.setattr(sync.herdr, "report_metadata", lambda kind, target, src, tokens, seq: calls.append(
        (kind, target, tokens)))
    head = "▾ A" + sync.GLOW_FLAG
    sync._save_sent({"pane:w6:pF:spulse": "●", "pane:w6:pF:grp": head, "pane:w7:pG:grp": "▾ B"}, time.time(), True)
    sync.pulse_tick()
    sync.pulse_tick()
    g = [sync.GLOW[sync.GLOW_SEQ[k]] for k in (1, 2)]
    assert calls == [("pane", "w6:pF", {"spulse": sync.PULSE_FRAMES[1]}), ("pane", "w6:pF", {"grp": head + g[0]}),
                     ("pane", "w6:pF", {"spulse": sync.PULSE_FRAMES[2]}), ("pane", "w6:pF", {"grp": head + g[1]})]
    assert len(set(sync.PULSE_FRAMES)) == sync.PULSE_SHADES and all(f.startswith("●") for f in sync.PULSE_FRAMES)
    assert len(sync.GLOW_SEQ) == len(sync.PULSE_FRAMES)   # one breath each: no jump when the frames wrap
    assert {f.replace(sync.PULSE_MARK, "") for f in sync.PULSE_FRAMES} == {"●"}  # one column: the row never shifts
    rules = setup.PULSE_TOKEN("$spulse")["rules"]
    assert [len(r["contains"]) for r in rules] == list(range(sync.PULSE_SHADES - 1, 0, -1))  # longest run first
    assert setup.PULSE_TOKEN("$spulse")["fg"] == "#ffffff"   # white, not blue
    assert [r["contains"] for r in setup.GRP_TOKEN["rules"]] == list(sync.GLOW[1:])
    assert all(r["token"] != "$pulse" for r in setup.SPACE_ROWS[0] if isinstance(r, dict))  # no project dots
    assert all(r["token"] != "$gpulse" for r in setup.AGENT_ROWS[0] if isinstance(r, dict))
    calls.clear()
    time.sleep(0.02)
    sync._save_sent({"pane:w6:pF:grp": "▾ A"}, time.time(), True)  # the project stopped working
    sync.pulse_tick()
    assert ("pane", "w6:pF", {"spulse": None}) in calls and ("pane", "w6:pF", {"grp": "▾ A"}) in calls


def test_agent_spawned_by_an_agent_counts_with_its_parent(tmp_path):
    """A background teammate's own helper (meta parentAgentId, spawnDepth 1) is part of the
    teammate: LEAD-5 showed ↳6 for 3 workflows + 1 teammate + its helper."""
    import json
    from navigator import model, sync
    tr = tmp_path / "S.jsonl"
    tr.write_text("{}\n")
    d = tmp_path / "S" / "subagents"
    d.mkdir(parents=True)
    for aid, meta in (("aplan-r4-x", {"name": "plan-r4", "agentType": "plan-r4", "requestShape": "background"}),
                      ("a9e5", {"agentType": "general-purpose", "parentAgentId": "aplan-r4-x", "spawnDepth": 1})):
        (d / f"agent-{aid}.jsonl").write_text("{}\n")
        (d / f"agent-{aid}.meta.json").write_text(json.dumps(meta))
    subs = live.claude_subagents(str(tr), time.time())
    assert sorted((s.name, s.parent) for s in subs) == [("general-purpose", "aplan-r4-x"), ("plan-r4", "")]
    a = model.Agent("claude", "working", projects.Project("/r", "R"), name="L", pane_id="p1", workflows=3,
                    subagents=subs)
    assert sync.work_mark(a) == "↳4"


def test_f1_opens_here_even_while_open_elsewhere(monkeypatch):
    """F1 opens the Navigator as a zoomed pane over the pane you are in (never herdr's modal
    popup); pressed there again it closes; pressed in another workspace it moves there."""
    from navigator import herdr, opennav
    w = {"panes": ["w1:p1", "w2:p1"], "focus": "w1:p1", "n": 0}
    calls = []

    def run(*args, **kw):
        calls.append(args)
        if args[:3] == ("plugin", "pane", "open"):
            w["n"] += 1
            pid = f"nav{w['n']}"
            w["covered"] = w["focus"]
            w["panes"].append(pid)
            w["focus"] = pid
            return {"plugin_pane": {"pane": {"pane_id": pid}}}
        if args[:3] == ("plugin", "pane", "close"):
            w["panes"].remove(args[3])
            if w["focus"] == args[3]:
                w["focus"] = w["covered"]                # herdr hands focus back to the covered pane
        if args[:3] == ("plugin", "pane", "open"):
            pass
        return {}
    monkeypatch.setattr(herdr, "run", run)
    monkeypatch.setattr(herdr, "snapshot", lambda: {"focused_pane_id": w["focus"], "focused_workspace_id": "w1",
                                                    "panes": [{"pane_id": x} for x in w["panes"]]})
    assert opennav.toggle("projects") == "opened"
    opened = calls[-1]
    assert "zoomed" in opened and "w1:p1" in opened and "NAV_FROM_PANE=w1:p1" in opened and "popup" not in opened
    w["focus"] = "w2:p1"                                 # clicked another space, Navigator still open
    assert opennav.toggle("projects") == "moved" and "nav1" not in w["panes"] and "w2:p1" in calls[-1]
    assert opennav.toggle("projects") == "closed" and not any(x.startswith("nav") for x in w["panes"])
    assert opennav.toggle("agents") == "opened"
    assert opennav.toggle("settings") == "moved"       # another tab key while on it: switch, keep it open
    assert "NAV_TAB=settings" in calls[-1] and "w2:p1" in calls[-1]
    doc = tomlkit.document()
    setup.install(doc, {})
    f1 = next(c for c in doc["keys"]["command"] if "f1" in list(c["key"]))
    assert f1["type"] == "shell" and "opennav projects" in f1["command"]


def test_navigator_pane_acts_on_the_pane_it_covers(monkeypatch):
    from navigator import opennav, panes
    monkeypatch.setenv("NAV_FROM_PANE", "w1:p1")
    monkeypatch.setenv("HERDR_PANE_ID", "w1:nav")
    monkeypatch.setenv("HERDR_TAB_ID", "w1:t1")
    opennav.as_pane()
    import os
    assert os.environ["HERDR_ACTIVE_PANE_ID"] == "w1:p1" and "HERDR_PANE_ID" not in os.environ
    snap = {"focused_tab_id": "w1:t1", "panes": [{"pane_id": "w1:p1", "label": "A"}, {"pane_id": "w1:nav", "label": "Navigator"}],
            "layouts": [{"tab_id": "w1:t1", "workspace_id": "w1", "zoomed": True, "area": {"width": 10, "height": 5},
                         "panes": [{"pane_id": "w1:p1", "rect": {}, "focused": False},
                                   {"pane_id": "w1:nav", "rect": {}, "focused": True}]}]}
    lay = panes.current(snap)
    assert [b.pane_id for b in lay.panes] == ["w1:p1"] and lay.panes[0].focused and not lay.zoomed
    for k in ("NAV_SELF_PANE", "HERDR_ACTIVE_PANE_ID"):
        monkeypatch.delenv(k, raising=False)


def test_registry_marks_sdk_runs_headless(tmp_path):
    reg = tmp_path / "claude" / "sessions"
    reg.mkdir(parents=True)
    for pid, sid, entry in ((os.getpid(), "typed", "cli"), (os.getpid(), "judge", "sdk-cli")):
        (reg / f"{sid}.json").write_text(json.dumps({
            "pid": pid, "sessionId": sid, "cwd": str(tmp_path), "kind": "interactive",
            "entrypoint": entry, "status": "busy"}), encoding="utf-8")
    got = {r.session_id: r.headless for r in live._claude_registry(time.time())}
    assert got == {"typed": False, "judge": True}
