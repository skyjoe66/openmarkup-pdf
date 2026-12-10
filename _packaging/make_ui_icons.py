"""Generate OpenMarkup PDF's toolbar and menu icons as SVG files.

The icons are original line drawings on a 20 x 20 grid with rounded
1.5-unit strokes. They draw in ``currentColor``; the app swaps that for
the theme's text colour when it loads them, so one file serves the light
and dark themes. Two accents are fixed: the highlighter's yellow line and
the red of Delete.

Run from the repository root after changing a shape:

    python _packaging/make_ui_icons.py

It rewrites ``openmarkup/resources/icons/*.svg``. Commit the result.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "openmarkup" / "resources" / "icons"

HIGHLIGHT = "#e0a800"
DANGER = "#d64545"

# Shapes are drawn around (0, 0) in a box from -10 to 10. Each value is SVG markup.
ICONS: dict[str, str] = {
    # File and view
    "open": "<path d='M-8 6V-6h5l2 2h9v10z'/>",
    "new": "<path d='M-6 -8h8l4 4v12h-12z'/><path d='M2 -8v4h4'/>",
    "combine": (
        "<path d='M-8 -8h7v10h-7z'/><path d='M1 -2h7v10h-7z'/><path d='M-1 -3l3 0M0 -5l2 2l-2 2'/>"
    ),
    "save": (
        "<rect x='-7' y='-7' width='14' height='14' rx='2'/><path d='M-4 -7v4h7v-4M-4 7v-4h8v4'/>"
    ),
    "print": (
        "<rect x='-8' y='-2' width='16' height='7' rx='1.5'/>"
        "<path d='M-5 -2v-5h10v5M-5 5v3h10v-3'/>"
    ),
    "panel": "<rect x='-8' y='-7' width='16' height='14' rx='2'/><path d='M-3 -7v14'/>",
    "prev": "<path d='M3 -6L-3 0L3 6'/>",
    "next": "<path d='M-3 -6L3 0L-3 6'/>",
    "first": "<path d='M5 -6L-1 0L5 6M-5 -6v12'/>",
    "last": "<path d='M-5 -6L1 0L-5 6M5 -6v12'/>",
    "zoom_out": "<path d='M-6 0h12'/>",
    "zoom_in": "<path d='M-6 0h12M0 -6v12'/>",
    "fit_width": "<path d='M-8 -6v12M8 -6v12M-5 0h10M-3 -2l-2 2l2 2M3 -2l2 2l-2 2'/>",
    "fit_page": "<path d='M-7 -3v-4h4M3 -7h4v4M7 3v4h-4M-3 7h-4v-4'/>",
    "undo": "<path d='M-3 -6L-7 -2L-3 2M-7 -2h9a4.5 4.5 0 0 1 0 9h-4'/>",
    "redo": "<path d='M3 -6L7 -2L3 2M7 -2h-9a4.5 4.5 0 0 0 0 9h4'/>",
    "find": "<circle cx='-1.5' cy='-1.5' r='5'/><path d='M2.5 2.5L7 7'/>",
    "copy": "<rect x='-4' y='-4' width='11' height='11' rx='1.5'/><path d='M-4 4h-3v-11h11v3'/>",
    # Comment
    "highlight": (
        f"<path d='M-7 7.5h14' stroke='{HIGHLIGHT}' stroke-width='3'/>"
        "<path d='M-4 3L3 -6L6 -3L-1 6z'/>"
    ),
    "underline": "<path d='M-4 -7v5a4 4 0 0 0 8 0v-5M-6 7h12'/>",
    "strikeout": "<path d='M-7 0h14M5 -5h-7a2.5 2.5 0 0 0 0 5M-5 5h7a2.5 2.5 0 0 0 0 -5'/>",
    "note": "<path d='M-7 -6h14v10h-7l-4 3v-3h-3z'/>",
    # Add
    "select": "<path d='M-5 -7V6l4 -3l3 5l2 -1l-3 -5h5z'/>",
    "text_box": "<rect x='-7' y='-7' width='14' height='14' rx='2'/><path d='M-3 -3h6M0 -3v7'/>",
    "rectangle": "<rect x='-7' y='-5' width='14' height='10' rx='1'/>",
    "line": "<path d='M-7 6L7 -6'/>",
    "arrow": "<path d='M-7 6L7 -6M1 -6h6v6'/>",
    "draw": "<path d='M-7 4c2 -7 5 -7 6 0s4 6 6 -1'/>",
    "picture": (
        "<rect x='-8' y='-6' width='16' height='12' rx='1.5'/>"
        "<path d='M-8 4l5 -5l4 4l3 -3l4 4'/><circle cx='3' cy='-2' r='1.2'/>"
    ),
    # Redact
    "mark_text": (
        "<rect x='-7' y='-5' width='14' height='5' rx='1' fill='currentColor'/><path d='M-7 4h9'/>"
    ),
    "mark_area": (
        "<rect x='-7' y='-6' width='14' height='12' rx='1' stroke-dasharray='2 2'/>"
        "<rect x='-3' y='-2' width='6' height='4' fill='currentColor'/>"
    ),
    "find_mark": (
        "<circle cx='-2' cy='-2' r='5'/><path d='M2 2L7 7'/>"
        "<rect x='-4.5' y='-3' width='5' height='2' fill='currentColor'/>"
    ),
    "apply": (
        "<rect x='-7' y='-7' width='14' height='14' rx='2'/>"
        "<rect x='-4' y='-3' width='8' height='3' fill='currentColor'/><path d='M-4 3h5'/>"
    ),
    "report": "<rect x='-6' y='-7' width='12' height='14' rx='1.5'/><path d='M-3 0l2 2l4 -4'/>",
    # Pages
    "rotate_left": "<path d='M-6 -7v5h5M-5.5 -2A6 6 0 1 1 -3 5'/>",
    "rotate_right": "<path d='M6 -7v5h-5M5.5 -2A6 6 0 1 0 3 5'/>",
    "insert_blank": (
        "<rect x='-8' y='-7' width='10' height='14' rx='1.5'/><path d='M6 -3v6M3 0h6'/>"
    ),
    "insert_file": (
        "<rect x='-2' y='-7' width='10' height='14' rx='1.5'/><path d='M-9 0h6M-5 -3l3 3l-3 3'/>"
    ),
    "move_pages": "<path d='M0 -7v14M-3 -4l3 -3l3 3M-3 4l3 3l3 -3'/>",
    "extract": (
        "<rect x='-8' y='-7' width='10' height='14' rx='1.5'/><path d='M0 0h8M5 -3l3 3l-3 3'/>"
    ),
    "split": (
        "<rect x='-8' y='-7' width='7' height='14' rx='1.5'/>"
        "<rect x='1' y='-7' width='7' height='14' rx='1.5'/>"
    ),
    "bookmark": "<path d='M-5 -7h10v14l-5 -4l-5 4z'/>",
    "delete": f"<path d='M-6 -4h12M-4 -4v10h8v-10M-2 -7h4' stroke='{DANGER}'/>",
    "close": "<path d='M-4 -4l8 8M4 -4l-8 8'/>",
    # Scanning and text recognition
    "scan": ("<path d='M-8 1h16v5h-16z'/><path d='M-6 1l4 -7h9'/><path d='M-5 3.5h4'/>"),
    "scan_insert": (
        "<path d='M-8 2h11v5h-11z'/><path d='M-6 2l3 -6h5'/><path d='M7 -6v6M4 -3h6'/>"
    ),
    "ocr": (
        "<path d='M-8 -4v-4h4M4 -8h4v4M8 4v4h-4M-4 8h-4v-4'/><path d='M-4 3l4 -7l4 7M-2.5 0.5h5'/>"
    ),
    "edit_scanned": (
        "<path d='M-8 -4v-4h4M4 -8h4v4M-4 8h-4v-4'/>"
        "<path d='M-4 -3h7M-4 0h4'/><path d='M1 7l1 -3l5 -5l2 2l-5 5z'/>"
    ),
    # Modes
    "mode_read": (
        "<path d='M0 -5C-3 -7 -6 -7 -8 -6V6C-6 5 -3 5 0 7C3 5 6 5 8 6V-6C6 -7 3 -7 0 -5z'/>"
        "<path d='M0 -5V7'/>"
    ),
    "mode_comment": "<path d='M-7 -6h14v10h-7l-4 3v-3h-3z'/><path d='M-4 -2h8M-4 1h5'/>",
    "mode_add": "<rect x='-7' y='-7' width='14' height='14' rx='2'/><path d='M0 -4v8M-4 0h8'/>",
    "mode_redact": (
        "<rect x='-7' y='-5' width='14' height='4' rx='1' fill='currentColor'/>"
        "<path d='M-7 3h14M-7 6h8'/>"
    ),
    "mode_pages": "<rect x='-4' y='-8' width='11' height='13' rx='1.5'/><path d='M-7 -4v11h10'/>",
    # Misc
    "settings": (
        "<circle r='2.5'/><path d='M0 -8v3M0 5v3M-8 0h3M5 0h3M-5.7 -5.7l2.1 2.1M3.6 3.6l2.1 2.1"
        "M-5.7 5.7l2.1 -2.1M3.6 -3.6l2.1 -2.1'/>"
    ),
    "keyboard": (
        "<rect x='-9' y='-5' width='18' height='11' rx='2'/>"
        "<path d='M-6 -2h1M-2 -2h1M2 -2h1M6 -2h0M-6 1h1M5 1h1M-3 3.5h6'/>"
    ),
}


def svg(body: str) -> str:
    """Wrap icon markup in a 20 x 20 SVG document."""
    return (
        "<svg xmlns='http://www.w3.org/2000/svg' width='20' height='20' viewBox='-10 -10 20 20' "
        "fill='none' stroke='currentColor' stroke-width='1.5' stroke-linecap='round' "
        f"stroke-linejoin='round' color='#000000'>{body}</svg>\n"
    )


def main() -> None:
    """Write every icon, and remove icon files that are no longer defined."""
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.svg"):
        if old.stem not in ICONS:
            old.unlink()
    for name, body in ICONS.items():
        (OUT / f"{name}.svg").write_text(svg(body), encoding="utf-8")
    print(f"Wrote {len(ICONS)} icons to {OUT}")


if __name__ == "__main__":
    main()
