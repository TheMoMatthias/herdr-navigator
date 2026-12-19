"""The Navigator's Control tab: daily operational controls in one glanceable screen.

Brings together the actions used most often without digging through Settings sub-pages:
  1. Accounts          switch saved logins, sign in / out per CLI
  2. Sessions cleanup  review & close idle sessions, relaunch sessions, open logon-ticked
  3. Herdr & Updates   update / restart / stop herdr, update Navigator, plus quick links to Tools
"""
from __future__ import annotations

import time
from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Select, Static

from . import accounts, herdrctl, profiles, updater
from .settings_ui import IdleReview
from .startup_ui import ContextMenu, Prompt, RelaunchSheet, background
from .ui import Btn, Choice


class ControlPane(VerticalScroll):
    DEFAULT_CSS = """
    ControlPane { height: 1fr; padding: 0 2; }
    .ctl-card { height: auto; margin: 0 0 1 0; padding: 0 1; border-left: tall $primary 45%; }
    .ctl-head { text-style: bold; margin: 0 0 0 0; }
    .ctl-row { height: 1; margin: 0 0 1 0; }
    .ctl-row.last { margin: 0; }
    .ctl-name { width: 10; text-style: bold; }
    .ctl-who { width: 1fr; color: $text-muted; }
    .ctl-row Select { width: 1fr; max-width: 26; }
    .ctl-row Button { margin: 0 1 0 0; min-width: 3; width: auto; }
    #ctl-sess-summary { margin: 0 0 1 0; }
    #ctl-herdr-status, #ctl-herdr-note, #ctl-herdr-progress, #ctl-nav-status { height: auto; }
    """

    def __init__(self, **kw) -> None:
        super().__init__(**kw)
        self.who: dict[str, str] = {}
        self.acct_shown: dict[str, str] = {}

    def compose(self) -> ComposeResult:
        # 0. Shared Antigravity Daemon & Today's Usage
        with Vertical(classes="ctl-card"):
            yield Static("Shared Server & Today's Usage", classes="ctl-head")
            yield Static("Checking shared agy daemon…", id="ctl-agy-status")
            yield Static("Loading today's token usage…", id="ctl-usage-summary")
            with Horizontal(classes="bar"):
                yield Btn("▶ Start / Ensure agy Remote Control", id="ctl-agy-start", variant="primary",
                          tooltip="Start the single shared agy remote-control serve daemon if offline")
                yield Btn("Full usage report", id="ctl-tool-usage",
                          tooltip="Open full token usage (today and last 7 days)")

        # 1. Accounts
        with Vertical(classes="ctl-card"):
            yield Static("Accounts", classes="ctl-head")
            yield Static("Switch saved logins or sign in; sessions relaunch automatically.", classes="hint")
            clis = accounts.clis()
            if not clis:
                yield Static("No CLI with a configured login command is installed.", classes="hint")
            for cli in clis:
                with Vertical(classes="acct"):
                    with Horizontal(classes="ctl-row"):
                        yield Static(cli, classes="ctl-name")
                        yield Static("…", id=f"ctl-who-{cli}", classes="ctl-who")
                    with Horizontal(classes="ctl-row last"):
                        if profiles.supported(cli):
                            yield Choice([], prompt="switch account", id=f"ctl-prof-{cli}")
                            yield Btn("Save as…", id=f"ctl-save-{cli}",
                                      tooltip="Save the current login under a name of your own")
                        yield Btn("🔑 Add another account", id=f"ctl-in-{cli}")
                        yield Btn("Sign out", id=f"ctl-out-{cli}")

        # 2. Sessions & Cleanup
        with Vertical(classes="ctl-card"):
            yield Static("Sessions & Cleanup", classes="ctl-head")
            yield Static("Loading live sessions…", id="ctl-sess-summary")
            with Horizontal(classes="bar"):
                yield Btn("Review & Close Idle…", id="ctl-idle", variant="primary",
                          tooltip="Pick idle sessions to close (conversations stay resumable in Sessions)")
                yield Btn("↻ Relaunch sessions…", id="ctl-relaunch",
                          tooltip="Restart running sessions in place under your current login")
                yield Btn("▶ Open logon-ticked now", id="ctl-open-ticked",
                          tooltip="Open every session ticked for logon that isn't running yet")

        # 3. Herdr & Updates
        with Vertical(classes="ctl-card"):
            yield Static("Herdr & Updates", classes="ctl-head")
            yield Static("Checking herdr…", id="ctl-herdr-status")
            yield Static("", id="ctl-herdr-note")
            with Horizontal(classes="bar"):
                yield Btn("⬇ Update herdr", id="ctl-herdr-upd", variant="primary", disabled=True,
                          tooltip="Install the newest herdr alongside the running one")
                yield Btn("↻ Restart herdr", id="ctl-herdr-rst", disabled=True,
                          tooltip="Stop herdr and open it again: layout and conversations come back")
                yield Btn("⏻ Stop herdr", id="ctl-herdr-stp", disabled=True,
                          tooltip="Stop herdr and everything running in it")
                yield Btn("⬇ Update Navigator", id="ctl-nav-upd", disabled=True,
                          tooltip="Update herdr-navigator from GitHub")
                yield Btn("⟳ Refresh", id="ctl-refresh")
            yield Static("", id="ctl-herdr-progress")
            yield Static("Checking Navigator…", id="ctl-nav-status")

        # 4. Quick Tools (keeps Layout & Settings 1 click away without crowding the tab bar)
        with Vertical(classes="ctl-card"):
            yield Static("Tools & Views", classes="ctl-head")
            with Horizontal(classes="bar"):
                yield Btn("▦ Layout map (F6)", id="ctl-tool-layout",
                          tooltip="Open the pane layout map and saved layouts")
                yield Btn("⚙ All settings", id="ctl-tool-settings",
                          tooltip="Open full Settings (logon, prompts, phone alerts, sidebar)")
                yield Btn("Keys (F4)", id="ctl-tool-keys",
                          tooltip="Open the live key bindings cheat sheet")

    def on_mount(self) -> None:
        self.refresh_all()

    def refresh_all(self) -> None:
        self.update_session_summary()
        self.check_agy_and_usage()
        self.load_accounts()
        self.check_system()
        self.check_nav_updates()

    @work(thread=True, exclusive=True, group="ctl-agy")
    def check_agy_and_usage(self) -> None:
        from datetime import date
        from . import startup, usage as _usage
        running, msg = startup.agy_server_summary()
        today = date.today().isoformat()
        by_cli: dict[str, int] = {}
        try:
            for (cli, _sid), su in _usage.collect().items():
                td = su.period(today)
                tok = td.fresh + td.out
                if tok > 0:
                    by_cli[cli] = by_cli.get(cli, 0) + tok
        except Exception:
            pass
        if by_cli:
            parts = [f"[{('G' if c in ('agy','gemini') else 'C' if c == 'claude' else c[:1].upper())}] {_usage.human(v)}"
                     for c, v in sorted(by_cli.items(), key=lambda kv: -kv[1])]
            u_text = "Today: " + "  ·  ".join(parts)
        else:
            u_text = "Today: no token usage recorded yet"
        self.app.call_from_thread(self._show_agy_and_usage, running, msg, u_text)

    def _show_agy_and_usage(self, running: bool, msg: str, u_text: str) -> None:
        self.query_one("#ctl-agy-status", Static).update(Text(msg, style="bold green" if running else "yellow"))
        self.query_one("#ctl-usage-summary", Static).update(Text(u_text, style="dim"))
        self.query_one("#ctl-agy-start", Button).disabled = running

    def update_session_summary(self) -> None:
        world = getattr(self.app, "world", None)
        el = self.query_one("#ctl-sess-summary", Static)
        if not world:
            el.update(Text("Waiting for live session data…", style="dim"))
            return
        total = len(world.agents)
        working = sum(1 for a in world.agents if a.status == "working")
        needs = sum(1 for a in world.agents if a.status in ("blocked", "reply", "done"))
        idle = sum(1 for a in world.agents if a.status in ("idle", "inactive"))
        parts = [f"{total} running"]
        if working:
            parts.append(f"{working} working")
        if needs:
            parts.append(f"{needs} needs you")
        if idle:
            parts.append(f"{idle} idle/inactive")
        el.update(Text("   ·   ".join(parts), style="bold" if needs else "dim"))

    # ---- Accounts -------------------------------------------------------------------------
    @work(thread=True, exclusive=True, group="ctl-accounts")
    def load_accounts(self) -> None:
        for cli in accounts.clis():
            who = accounts.status(cli)
            self.app.call_from_thread(self._show_account, cli, who)

    def _show_account(self, cli: str, who: str) -> None:
        self.who[cli] = who
        act = profiles.active(cli)
        out_ = who.startswith("not ") or who in ("", "?")
        try:
            self.query_one(f"#ctl-who-{cli}", Static).update(
                Text(("○ " if out_ else "● ") + who, style="dim" if out_ else "bold"))
            self.query_one(f"#ctl-in-{cli}", Button).label = "🔑 Sign in" if out_ else "🔑 Add another account"
            self.query_one(f"#ctl-out-{cli}", Button).disabled = out_
            if profiles.supported(cli):
                sel = self.query_one(f"#ctl-prof-{cli}", Select)
                self.acct_shown[cli] = act
                sel.set_options([(profiles.label(cli, n).split(" · ")[0][:40] or n, n) for n in profiles.names(cli)])
                if act in profiles.names(cli):
                    sel.value = act
        except Exception:
            pass

    @on(Select.Changed)
    def _prof_picked(self, ev: Select.Changed) -> None:
        sid = ev.select.id or ""
        if not sid.startswith("ctl-prof-") or ev.value is Select.NULL:
            return
        cli = sid[len("ctl-prof-"):]
        if str(ev.value) == self.acct_shown.get(cli):
            return
        self.acct_shown[cli] = str(ev.value)
        self.app.notify(f"{cli}: switching to {ev.value}…", timeout=4)
        self._switch_profile(cli, str(ev.value))

    @work(thread=True, group="ctl-switch")
    def _switch_profile(self, cli: str, name: str) -> None:
        msg = accounts.switch(cli, name)
        self.app.call_from_thread(self.app.notify, msg, title=cli,
                                  severity="error" if msg.startswith("✗") else "information", timeout=8)
        self.app.call_from_thread(self.load_accounts)

    def _save_profile(self, cli: str) -> None:
        def done(name):
            if not name:
                return
            msg = profiles.save_as(cli, name, self.who.get(cli, ""))
            self.app.notify(msg, title=cli, severity="error" if msg.startswith("✗") else "information")
            self.load_accounts()
        self.app.push_screen(Prompt(f"Save the current {cli} login as profile", "e.g. work, private"), done)

    def _confirm_sign_out(self, cli: str, button: Button) -> None:
        r = button.region
        self.app.push_screen(
            ContextMenu([("-h", f"Sign out of {cli}?"), ("out", "Sign out")], (r.x, r.y + 1)),
            lambda c: c == "out" and self._sign_out(cli),
        )

    def _sign_out(self, cli: str) -> None:
        def out():
            msg = accounts.sign_out(cli)
            if msg.startswith("✗"):
                return msg
            return f"{cli}: sign-out opened in a new tab."
        self.app.finish(out, busy=f"Opening {cli} sign-out…", after=self.load_accounts)

    # ---- Idle review ----------------------------------------------------------------------
    @work(thread=True, exclusive=True, group="ctl-idle")
    def _review_idle(self) -> None:
        from . import tidy
        world = getattr(self.app, "world", None)
        if not world:
            self.app.call_from_thread(self.app.notify, "No live session data yet.", timeout=4)
            return
        items = tidy.review(world)
        if not items:
            self.app.call_from_thread(self.app.notify, "No idle sessions to review right now.", timeout=4)
            return
        self.app.call_from_thread(self.app.push_screen, IdleReview(items))

    # ---- Herdr & Navigator updates --------------------------------------------------------
    @work(thread=True, exclusive=True, group="ctl-system")
    def check_system(self) -> None:
        self.app.call_from_thread(self.query_one("#ctl-herdr-status", Static).update, Text("Checking herdr…", style="dim"))
        st = herdrctl.status()
        latest = herdrctl.latest() if st.ok else ""
        self.app.call_from_thread(self._show_system, st, latest)

    def _show_system(self, st, latest: str) -> None:
        status = self.query_one("#ctl-herdr-status", Static)
        note = self.query_one("#ctl-herdr-note", Static)
        upd = self.query_one("#ctl-herdr-upd", Button)
        rst = self.query_one("#ctl-herdr-rst", Button)
        stp = self.query_one("#ctl-herdr-stp", Button)
        if not st.ok:
            status.update(Text("✗ " + st.why, style="bold red"))
            note.update("")
            upd.disabled = rst.disabled = stp.disabled = True
            return
        more = herdrctl.newer(latest, st.client)
        server = (Text.assemble(("● running ", "bold green"), (st.server, "bold")) if st.running
                  else Text("○ not running", style="bold yellow"))
        line = Text.assemble(("herdr ", "bold"), ("installed ", "dim"), (st.client, "bold"), ("  ·  server ", "dim"))
        line.append_text(server)
        if latest:
            line.append("  ·  latest ", style="dim")
            line.append(latest, style="bold green" if more else "bold")
        status.update(line)
        msgs = []
        if more:
            msgs.append(Text(f"⬆ herdr {latest} is available.", style="green"))
        if st.running and (st.stale or herdrctl.newer(st.client, st.server)):
            msgs.append(Text(f"Running herdr ({st.server}) is older than installed {st.client}: restart to apply.",
                             style="yellow"))
        note.update(Text("\n").join(msgs) if msgs else "")
        upd.disabled = not more
        rst.disabled = not (st.running and herdrctl.can_restart())
        stp.disabled = not st.running

    @work(thread=True, exclusive=True, group="ctl-nav-upd")
    def check_nav_updates(self) -> None:
        self.app.call_from_thread(self.query_one("#ctl-nav-status", Static).update,
                                  Text("Checking Navigator…", style="dim"))
        st = updater.check()
        self.app.call_from_thread(self._show_nav_updates, st)

    def _show_nav_updates(self, st) -> None:
        el = self.query_one("#ctl-nav-status", Static)
        btn = self.query_one("#ctl-nav-upd", Button)
        btn.disabled = not (st.ok and st.behind and not st.dirty and not st.ahead)
        if not st.ok:
            el.update(Text("Navigator: ✗ " + st.why, style="dim"))
            return
        if st.behind:
            el.update(Text.assemble(("Navigator: ", "bold"), (f"⬆ {st.latest} available ", "bold green"),
                                    (f"({st.behind} change{'s' * (st.behind != 1)})", "dim")))
        else:
            extra = f" · {st.ahead} local" if st.ahead else ""
            el.update(Text.assemble(("Navigator: ", "bold"), ("● up to date ", "bold green"),
                                    (f"({st.version}{extra})", "dim")))

    @work(thread=True, exclusive=True, group="ctl-nav-run")
    def _run_nav_update(self) -> None:
        self.app.call_from_thread(self.query_one("#ctl-nav-status", Static).update, Text("Updating Navigator…", style="bold"))
        with updater.exclusive() as got:
            msg = updater.update() if got else "✗ An update is already running; try again in a minute."
        bad = msg.startswith("✗")
        self.app.call_from_thread(self.app.notify, msg + ("" if bad else "  Reopen F1 to apply."),
                                  title="Update", severity="error" if bad else "information", timeout=10)
        self.app.call_from_thread(self.check_nav_updates)

    def _confirm_system(self, what: str, button: Button) -> None:
        total, working = herdrctl.agents()
        verb = "Restart" if what == "restart" else "Stop"
        items = [("-h", f"{verb} herdr?")]
        if total:
            items.append(("-n", f"{total} agent{'s' * (total != 1)} end{'s' * (total == 1)}"
                                + (f", {working} working now" if working else "") + "."))
        items.append(("-b", "The layout and conversations come back."))
        items.append((what, f"{verb} herdr"))
        r = button.region
        self.app.push_screen(ContextMenu(items, (r.x, r.y + 1)), lambda c: c == what and self._system_action(what))

    def _system_action(self, what: str) -> None:
        ok = herdrctl.restart() if what == "restart" else herdrctl.stop()
        msg = {"restart": "Restarting herdr: a new window opens in a moment.", "stop": "Stopping herdr…"}[what]
        self.app.notify(msg if ok else f"✗ Could not {what} herdr.", title="herdr",
                        severity="information" if ok else "error", timeout=8)

    @work(thread=True, exclusive=True, group="ctl-herdr-upd")
    def _watch_herdr_update(self) -> None:
        prog = self.query_one("#ctl-herdr-progress", Static)
        end = time.time() + 300
        done = ok = False
        said = "starting…"
        while time.time() < end and not done:
            done, ok, said = herdrctl.update_progress()
            self.app.call_from_thread(prog.update, Text("Updating herdr: " + said, style="dim"))
            if not done:
                time.sleep(1.0)
        self.app.call_from_thread(self.app.notify,
                                  "herdr updated. Restart herdr when ready." if ok else f"✗ herdr update: {said}",
                                  title="herdr", severity="information" if ok else "error", timeout=10)
        self.app.call_from_thread(self.check_system)

    # ---- Button router --------------------------------------------------------------------
    @on(Button.Pressed)
    def _press(self, ev: Button.Pressed) -> None:
        bid = ev.button.id or ""
        if bid.startswith("ctl-in-"):
            cli = bid[7:]
            self.app.finish(lambda: accounts.sign_in(cli), after=self.load_accounts)
        elif bid.startswith("ctl-out-"):
            self._confirm_sign_out(bid[8:], ev.button)
        elif bid.startswith("ctl-save-"):
            self._save_profile(bid[9:])
        elif bid == "ctl-idle":
            self._review_idle()
        elif bid == "ctl-relaunch":
            if getattr(self.app, "world", None):
                self.app.push_screen(RelaunchSheet(self.app.world))
        elif bid == "ctl-open-ticked":
            background("navigator.restore", "open")
            self.app.notify("Opening logon-ticked sessions in the background…", timeout=4)
        elif bid == "ctl-herdr-upd":
            self.query_one("#ctl-herdr-upd", Button).disabled = True
            if herdrctl.start_update():
                self._watch_herdr_update()
            else:
                self.app.notify("✗ Could not start herdr update.", title="herdr", severity="error")
        elif bid == "ctl-herdr-rst":
            self._confirm_system("restart", ev.button)
        elif bid == "ctl-herdr-stp":
            self._confirm_system("stop", ev.button)
        elif bid == "ctl-nav-upd":
            self._run_nav_update()
        elif bid == "ctl-agy-start":
            from . import startup
            self.app.finish(lambda: "● Shared agy server running" if startup.ensure_agy_shared_server() else "✗ Could not start shared agy server",
                            after=self.check_agy_and_usage)
        elif bid == "ctl-refresh":
            self.refresh_all()
        elif bid == "ctl-tool-layout":
            self.app.action_tab("panes")
        elif bid == "ctl-tool-usage":
            self.app.action_tab("usage")
        elif bid == "ctl-tool-settings":
            self.app.action_tab("settings")
        elif bid == "ctl-tool-keys":
            self.app.run_worker(self.app.open_settings("keys"))
