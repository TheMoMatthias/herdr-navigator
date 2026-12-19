"""Tests for the simplified Navigator redesign (ControlPane, unified search, hidden secondary tabs, calm status)."""
from __future__ import annotations

import asyncio
import time

from textual.widgets import Input, TabbedContent

from navigator import accounts, app as nav_app, herdrctl, model, profiles, projects, settings, status, updater
from navigator.control_ui import ControlPane
from navigator.sessions import Session


def test_calm_tab_bar_status_line(monkeypatch):
    monkeypatch.setattr(status.herdr, "snapshot", lambda: (_ for _ in ()).throw(OSError("offline")))
    line = status.line()
    assert "F1 Navigator · F5 Menu" in line
    assert "F2 Sessions" not in line
    assert "F6 Layout" not in line


def test_compact_spaces_defaults_false(tmp_path, monkeypatch):
    monkeypatch.setenv("HERDR_PLUGIN_CONFIG_DIR", str(tmp_path))
    settings.load.cache_clear()
    try:
        assert settings.load().compact_spaces is False
        settings.save_values("sidebar", {"compact_spaces": True})
        assert settings.load().compact_spaces is True
    finally:
        settings.load.cache_clear()


def test_control_tab_unified_search_and_secondary_tabs(tmp_path, monkeypatch):
    monkeypatch.setenv("HERDR_PLUGIN_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("HERDR_PLUGIN_STATE_DIR", str(tmp_path / "state"))
    (tmp_path / "cfg").mkdir()
    (tmp_path / "cfg" / "navigator.toml").write_text("[hide]\npatterns = []\n", encoding="utf-8")
    settings.load.cache_clear()
    projects.clear_cache()

    repo = tmp_path / "alpha"
    repo.mkdir()
    p = projects.Project(projects.key(str(repo)), "alpha", "", str(repo))
    sess = Session("agy", "s-agy-1", str(repo), "Migrate billing service", "migrate", "", time.time(), "")
    agent = model.Agent("claude", "idle", p, name="main-claude", session_id="s-c-1", pane_id="w1:p1", workspace_id="w1")
    view = model.ProjectView(p, agents=[agent], sessions=[sess], in_sidebar=True)
    world = model.World([view], [agent], [], [sess], {"s-c-1": agent}, "w1", {})

    monkeypatch.setattr(model, "build", lambda: world)
    monkeypatch.setattr(nav_app.panes, "current", lambda snap=None, names=None: None)
    monkeypatch.setattr(nav_app.model.herdr, "snapshot", lambda: {"panes": [], "workspaces": [], "agents": []})
    monkeypatch.setattr(accounts, "clis", lambda: {"claude": {}})
    monkeypatch.setattr(accounts, "status", lambda cli: "me@example.com")
    monkeypatch.setattr(profiles, "supported", lambda cli: False)
    monkeypatch.setattr(updater, "check", lambda fetch=True: updater.State(True, version="0.16.3", latest="0.16.3"))
    monkeypatch.setattr(herdrctl, "status", lambda: herdrctl.Status(True, "", "0.9.5", "0.9.5", True, False))
    monkeypatch.setattr(herdrctl, "latest", lambda timeout=8: "0.9.5")

    async def scenario():
        app = nav_app.Navigator("projects")
        async with app.run_test(size=(140, 42)) as pilot:
            await pilot.pause(0.3)
            tc = app.query_one("#tabs", TabbedContent)
            # Secondary tabs start hidden
            assert tc.get_tab("panes").display is False
            assert tc.get_tab("usage").display is False

            # Unified search in Projects matches by session title and CLI
            flt = app.query_one("#proj-filter", Input)
            flt.value = "billing"
            app.fill_projects()
            await pilot.pause()
            assert app.query_one("#proj-table").row_count == 1

            # Opening Control tab mounts ControlPane lazily
            app.action_tab("control")
            await pilot.pause(0.3)
            assert len(app.query(ControlPane)) == 1

            # Clicking Layout tool reveals and activates the hidden panes tab
            app.action_tab("panes")
            await pilot.pause()
            assert tc.get_tab("panes").display is True
            assert tc.active == "panes"

    asyncio.run(scenario())
    settings.load.cache_clear()
    projects.clear_cache()
