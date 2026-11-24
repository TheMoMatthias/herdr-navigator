"""herdr's "new session in this project" starts in the repo root, even from a worktree's Space;
the worktree is offered as a tick. Choosing a worktree row on purpose still starts in it."""
from test_app_ui import isolated, run_app  # noqa: F401  (isolated: autouse fixture)

from navigator import projects


def _root(tmp_path):
    return projects.Project(projects.key(str(tmp_path / "proj")), "proj", "", str(tmp_path / "proj"))


def _spy(monkeypatch):
    import navigator.app as A
    started = []
    monkeypatch.setattr(A.launch, "new_session", lambda world, p, folder, cli, name, prefs, branch, focus=True:
                        started.append((p.worktree, folder)) or "ok")
    return started


def test_new_here_from_a_worktree_space_defaults_to_the_repo_root(tmp_path, monkeypatch):
    from navigator.app import WT_SEP
    from navigator.startup_ui import NewSession
    started = _spy(monkeypatch)
    root = _root(tmp_path)

    async def scenario(app, pilot):
        app.action_new_dialog(root.root + WT_SEP + "feat", prefer_root=True)
        await pilot.pause(0.3)
        assert isinstance(app.screen, NewSession)
        assert app.screen.query_one("#ns-folder").value == root.path
        assert app.screen.query("#ns-inwt")  # the worktree is one tick away
        app.screen._go()
        await pilot.pause(0.5)
        assert started == [("", root.path)]
    run_app(tmp_path, monkeypatch, scenario)


def test_ticking_the_worktree_starts_there(tmp_path, monkeypatch):
    from navigator.app import WT_SEP
    started = _spy(monkeypatch)
    root = _root(tmp_path)
    wt_path = str(tmp_path / "proj-wt")

    async def scenario(app, pilot):
        app.action_new_dialog(root.root + WT_SEP + "feat", prefer_root=True)
        await pilot.pause(0.3)
        app.screen.query_one("#ns-inwt").value = True
        await pilot.pause(0.2)
        assert app.screen.query_one("#ns-folder").value == wt_path
        app.screen._go()
        await pilot.pause(0.5)
        assert started == [("feat", wt_path)]
    run_app(tmp_path, monkeypatch, scenario)


def test_a_worktree_chosen_on_purpose_still_starts_in_it(tmp_path, monkeypatch):
    from navigator.app import WT_SEP
    started = _spy(monkeypatch)
    root = _root(tmp_path)
    wt_path = str(tmp_path / "proj-wt")

    async def scenario(app, pilot):
        app.action_new_dialog(root.root + WT_SEP + "feat")
        await pilot.pause(0.3)
        assert app.screen.query_one("#ns-folder").value == wt_path and not app.screen.query("#ns-inwt")
        app.screen._go()
        await pilot.pause(0.5)
        assert started == [("feat", wt_path)]
    run_app(tmp_path, monkeypatch, scenario)
