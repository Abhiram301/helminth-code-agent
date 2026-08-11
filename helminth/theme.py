"""
helminth.theme -- deliberate color palette and styled Rich components.

Accent:  amber/rust  (color(214))
System:  dim grey    (color(240))
Tools:   read=blue(74), write=amber(214), shell=rust(167), list=teal(73)
Error:   red(196)
Success: green(76)
"""

import sys

# Force UTF-8 output on Windows before Rich Console is created.
# Must happen before any Console() instantiation so the file reference
# passed to Console is already the reconfigured stream.
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from rich.console import Console
from rich.theme import Theme

# --- Palettes ----------------------------------------------------------------

THEMES = {
    "default": {
        "ACCENT": "color(214)",
        "ACCENT_DIM": "color(136)",
        "META": "color(240)",
        "USER": "color(69)",
        "TOOL_READ": "color(74)",
        "TOOL_WRITE": "color(214)",
        "TOOL_SHELL": "color(167)",
        "TOOL_LIST": "color(73)",
        "SUCCESS": "color(76)",
        "ERROR": "color(196)",
        "WARN": "color(220)",
        "PT_QMARK": "fg:#d97706 bold",
        "PT_ANSWER": "fg:#d97706 bold",
        "PT_POINTER": "fg:#d97706 bold",
        "PT_HIGHLIGHTED": "fg:#d97706 bold",
        "PT_SELECTED": "fg:#d97706 bold",
    },
    "ocean": {
        "ACCENT": "color(39)",     # cyan/blue
        "ACCENT_DIM": "color(24)",
        "META": "color(240)",
        "USER": "color(214)",
        "TOOL_READ": "color(114)",
        "TOOL_WRITE": "color(39)",
        "TOOL_SHELL": "color(167)",
        "TOOL_LIST": "color(73)",
        "SUCCESS": "color(76)",
        "ERROR": "color(196)",
        "WARN": "color(220)",
        "PT_QMARK": "fg:#0ea5e9 bold",
        "PT_ANSWER": "fg:#0ea5e9 bold",
        "PT_POINTER": "fg:#0ea5e9 bold",
        "PT_HIGHLIGHTED": "fg:#0ea5e9 bold",
        "PT_SELECTED": "fg:#0ea5e9 bold",
    }
}

ACTIVE_THEME_NAME = "default"

def get_theme_color(key: str) -> str:
    return THEMES[ACTIVE_THEME_NAME].get(key, THEMES["default"][key])

ACCENT        = THEMES["default"]["ACCENT"]
ACCENT_DIM    = THEMES["default"]["ACCENT_DIM"]
META          = THEMES["default"]["META"]
SUCCESS       = THEMES["default"]["SUCCESS"]
ERROR         = THEMES["default"]["ERROR"]
WARN          = THEMES["default"]["WARN"]
USER_COLOR    = THEMES["default"]["USER"]


def _build_rich_theme(theme_name: str) -> Theme:
    t = THEMES.get(theme_name, THEMES["default"])
    return Theme({
        "accent":       t["ACCENT"],
        "accent.dim":   t["ACCENT_DIM"],
        "meta":         t["META"],
        "user":         t["USER"],
        "tool.read":    t["TOOL_READ"],
        "tool.write":   t["TOOL_WRITE"],
        "tool.shell":   t["TOOL_SHELL"],
        "tool.list":    t["TOOL_LIST"],
        "success":      t["SUCCESS"],
        "error":        t["ERROR"],
        "warn":         t["WARN"],
        "panel.border": t["ACCENT_DIM"],
    })

HELMINTH_THEME = _build_rich_theme("default")

# legacy_windows=False bypasses the Win32 LegacyWindowsTerm renderer
# that ignores Python's stdout encoding reconfiguration.
# file=sys.stdout uses the already-reconfigured stream object.
console = Console(
    theme=HELMINTH_THEME,
    highlight=False,
    legacy_windows=False,
    file=sys.stdout,
)

def apply_theme(theme_name: str):
    global ACTIVE_THEME_NAME, ACCENT, ACCENT_DIM, META, SUCCESS, ERROR, WARN, USER_COLOR
    if theme_name not in THEMES:
        theme_name = "default"
    ACTIVE_THEME_NAME = theme_name
    
    t = THEMES[theme_name]
    ACCENT = t["ACCENT"]
    ACCENT_DIM = t["ACCENT_DIM"]
    META = t["META"]
    SUCCESS = t["SUCCESS"]
    ERROR = t["ERROR"]
    WARN = t["WARN"]
    USER_COLOR = t["USER"]
    
    console.push_theme(_build_rich_theme(theme_name))

# --- ASCII glyph ------------------------------------------------------------

LOGO = """\
    .----.
  / .--. \\
 | |    | |
  \\ '--' /
    '----'"""
