"""
assets/make_icon.py -- Generate assets/helminth.ico for use by PyInstaller and Inno Setup.

Draws a stylised "H" lettermark (teal on near-black) in all standard ICO sizes.
Run once: python assets/make_icon.py
Requires: pip install Pillow
"""

import sys
from pathlib import Path

try:
    from PIL import Image, ImageDraw
except ImportError:
    sys.exit("Pillow is required: pip install Pillow")

SIZES = [16, 32, 48, 256]

# Colours matching helminth's accent teal theme
BG_COLOR   = (13,  17,  23)   # near-black
FG_COLOR   = (32, 178, 170)   # teal accent (matches theme ACCENT)
GLOW_COLOR = (20, 100,  96)   # darker teal for worm-dot motif

OUT_PATH = Path(__file__).parent / "helminth.ico"


def draw_frame(size: int) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Rounded rectangle background
    margin = max(1, size // 16)
    r = max(2, size // 8)
    draw.rounded_rectangle(
        [margin, margin, size - margin - 1, size - margin - 1],
        radius=r,
        fill=BG_COLOR,
    )

    # "H" lettermark — three rectangles: left leg, right leg, crossbar
    pad    = max(2, int(size * 0.18))
    stroke = max(1, int(size * 0.14))
    mid_h  = size // 2
    bar    = max(1, int(size * 0.10))

    # Left vertical leg
    draw.rectangle([pad, pad, pad + stroke, size - pad], fill=FG_COLOR)
    # Right vertical leg
    draw.rectangle([size - pad - stroke, pad, size - pad, size - pad], fill=FG_COLOR)
    # Horizontal crossbar
    draw.rectangle([pad, mid_h - bar, size - pad, mid_h + bar], fill=FG_COLOR)

    # Small teal dot (worm motif) bottom-right corner on larger sizes
    if size >= 48:
        dot_r = max(2, size // 14)
        cx = size - pad - stroke // 2
        cy = size - pad - stroke // 2
        draw.ellipse(
            [cx - dot_r, cy - dot_r, cx + dot_r, cy + dot_r],
            fill=GLOW_COLOR,
        )

    return img


def main():
    frames = [draw_frame(s) for s in SIZES]
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    frames[-1].save(
        OUT_PATH,
        format="ICO",
        sizes=[(s, s) for s in SIZES],
        append_images=frames[:-1],
    )
    print(f"Written: {OUT_PATH}  ({OUT_PATH.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
