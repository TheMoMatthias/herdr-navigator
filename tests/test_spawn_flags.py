"""No background spawn may use DETACHED_PROCESS: on Windows it opens an empty Windows Terminal window
for every console program the detached process starts (navigator/spawn.py says why)."""
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

from navigator import spawn

SRC = Path(__file__).resolve().parent.parent / "navigator"


def test_no_module_spawns_detached():
    bad = []
    for f in SRC.glob("*.py"):
        if f.name == "spawn.py":
            continue
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"DETACHED_PROCESS|0x0*8\b(?!\d)|\b0x00000008\b", line):
                bad.append(f"{f.name}:{n}: {line.strip()}")
    assert not bad, "use spawn.BACKGROUND instead:\n" + "\n".join(bad)


@pytest.mark.skipif(os.name != "nt", reason="Windows consoles")
def test_background_flags_give_a_hidden_console_not_none():
    assert spawn.BACKGROUND & subprocess.CREATE_NO_WINDOW
    assert not spawn.BACKGROUND & subprocess.DETACHED_PROCESS


def _open_consoles() -> set[str]:
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq OpenConsole.exe", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW).stdout
    return {ln.split('","')[1] for ln in out.splitlines() if ln.startswith('"OpenConsole')}


@pytest.mark.skipif(os.name != "nt", reason="Windows consoles")
def test_a_background_console_python_and_its_children_open_no_window():
    """The case that opened windows: a console python.exe (the venv launcher) started in the background,
    which itself starts console programs. Windows Terminal hosts a visible console as OpenConsole.exe."""
    def opened_by_one_run() -> set[str]:
        before = _open_consoles()
        p = subprocess.Popen([sys.executable, "-c",
                              "import subprocess,time; subprocess.run(['cmd','/c','ver']); time.sleep(6)"],
                             creationflags=spawn.BACKGROUND, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        try:
            time.sleep(3)
            return _open_consoles() - before
        finally:
            p.wait(timeout=30)

    # another program may open a window meanwhile: ours would open one on every run, so two in a row
    assert not opened_by_one_run() or not opened_by_one_run()
