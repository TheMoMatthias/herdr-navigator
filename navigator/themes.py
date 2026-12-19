"""Curated custom themes for herdr, layered over herdr's built-in base themes via `[theme.custom]`."""
from __future__ import annotations

CUSTOM_THEMES: dict[str, dict] = {
    "pure-black": {
        "label": "Pure Black (OLED, no blue)",
        "base": "vesper",
        "custom": {
            "sidebar_bg": "#000000",
            "panel_bg": "#000000",
            "active_row_bg": "#000000",
            "selection_bg": "#141414",
            "accent": "#d4d4d4",
        },
        "palette": {"accent": "#d4d4d4", "bg": "#000000"},
    },
    "google-dark": {
        "label": "Google Dark (Material)",
        "base": "one-dark",
        "custom": {
            "sidebar_bg": "#131314",
            "panel_bg": "#131314",
            "active_row_bg": "#1e1f20",
            "selection_bg": "#282a2c",
            "accent": "#8ab4f8",
            "text": "#e3e3e3",
        },
        "palette": {"accent": "#8ab4f8", "bg": "#131314"},
    },
    "claude-dark": {
        "label": "Claude Dark (Warm Charcoal)",
        "base": "gruvbox",
        "custom": {
            "sidebar_bg": "#1a1917",
            "panel_bg": "#1a1917",
            "active_row_bg": "#242220",
            "selection_bg": "#2e2b28",
            "accent": "#d97757",
            "text": "#e8e6e3",
        },
        "palette": {"accent": "#d97757", "bg": "#1a1917"},
    },
    "graphite": {
        "label": "Graphite (Neutral Slate)",
        "base": "vesper",
        "custom": {
            "sidebar_bg": "#141416",
            "panel_bg": "#141416",
            "active_row_bg": "#1c1c20",
            "selection_bg": "#27272a",
            "accent": "#e4e4e7",
            "text": "#e4e4e7",
        },
        "palette": {"accent": "#e4e4e7", "bg": "#141416"},
    },
    "matrix-green": {
        "label": "Matrix Green (Terminal)",
        "base": "vesper",
        "custom": {
            "sidebar_bg": "#070b07",
            "panel_bg": "#070b07",
            "active_row_bg": "#0d140d",
            "selection_bg": "#132013",
            "accent": "#4ade80",
            "green": "#4ade80",
            "text": "#d1fae5",
        },
        "palette": {"accent": "#4ade80", "bg": "#070b07"},
    },
    "amber-cli": {
        "label": "Amber CLI (Retro Phosphor)",
        "base": "gruvbox",
        "custom": {
            "sidebar_bg": "#100e09",
            "panel_bg": "#100e09",
            "active_row_bg": "#1a160e",
            "selection_bg": "#262014",
            "accent": "#f59e0b",
            "text": "#fef3c7",
        },
        "palette": {"accent": "#f59e0b", "bg": "#100e09"},
    },
    "obsidian-violet": {
        "label": "Obsidian Violet",
        "base": "vesper",
        "custom": {
            "sidebar_bg": "#0b0b0f",
            "panel_bg": "#0b0b0f",
            "active_row_bg": "#13131a",
            "selection_bg": "#1e1e2a",
            "accent": "#a78bfa",
            "text": "#e4e4e7",
        },
        "palette": {"accent": "#a78bfa", "bg": "#0b0b0f"},
    },
}

BUILTIN_THEMES = (
    "vesper",
    "one-dark",
    "gruvbox",
    "terminal",
    "tokyo-night",
    "dracula",
    "nord",
    "solarized",
    "kanagawa",
    "rose-pine",
    "catppuccin",
)


def detect_theme(cfg: dict) -> str:
    """Return the active custom preset key if `[theme.custom]` matches one, else `[theme] name`."""
    th = cfg.get("theme") or {}
    base = str(th.get("name", "vesper"))
    custom = th.get("custom") or {}
    if isinstance(custom, dict) and custom:
        for key, spec in CUSTOM_THEMES.items():
            if spec["base"] == base and all(custom.get(k) == v for k, v in spec["custom"].items()):
                return key
    return base if base in BUILTIN_THEMES else "vesper"
