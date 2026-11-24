"""Creation flags for processes that run in the background and outlive their caller.

Windows: its own process group and its own HIDDEN console (CREATE_NO_WINDOW), never
DETACHED_PROCESS. A detached process has no console at all, and Windows ignores CREATE_NO_WINDOW
next to it: then the console program it starts (the venv launcher's real interpreter, git,
herdr, cmd) gets a new VISIBLE console each, which Windows Terminal shows as an empty window,
left open when that program fails (measured 11-24: one window per mirror reconcile, hundreds
of windows and 13k Windows Terminal threads in a day). With a hidden console of its own, every
descendant inherits it and no window ever opens. tests/test_spawn_flags.py keeps it that way.
"""
from __future__ import annotations

import os
import subprocess

if os.name == "nt":
    BACKGROUND = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    BREAKAWAY = subprocess.CREATE_BREAKAWAY_FROM_JOB
else:
    BACKGROUND = 0
    BREAKAWAY = 0
