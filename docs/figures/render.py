"""Render docs/figures/*.svg to PNG with headless Edge or Chrome, to look at them while editing.

    python docs/figures/render.py OUT_DIR [name.svg ...]
"""

import re
import subprocess
import sys
from pathlib import Path

BROWSERS = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe", "msedge", "google-chrome", "chromium"]


def browser() -> str:
    for b in BROWSERS:
        if Path(b).exists() or "\\" not in b:
            return b
    raise SystemExit("no Edge/Chrome found")


def render(svg: Path, out: Path) -> Path:
    head = svg.read_text(encoding="utf-8")[:400]
    w, h = (int(float(x)) for x in re.search(r'width="([\d.]+)" height="([\d.]+)"', head).groups())
    png = out / (svg.stem + ".png")
    subprocess.run([browser(), "--headless=new", "--disable-gpu", "--hide-scrollbars", f"--window-size={w},{h}",
                    f"--screenshot={png}", svg.resolve().as_uri()], check=True, capture_output=True)
    return png


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    here = Path(__file__).parent
    names = sys.argv[2:] or sorted(p.name for p in here.glob("*.svg"))
    for name in names:
        print(render(here / name, out))
