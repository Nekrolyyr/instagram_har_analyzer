"""Small WebP thumbnails of the saved media files (``data/media/<owner>/<date>_<code>[_<n>].<ext>``).

Images are resized with Pillow. For videos a frame is taken with ffmpeg when it is on PATH;
otherwise the medium gets no thumbnail. Missing Pillow means no thumbnails at all.
"""

import io
import logging
import shutil
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)

IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp")
VIDEO_EXT = (".mp4",)


def _code_and_position(path: Path) -> tuple[str, int] | None:
    stem = path.name.split(".", 1)[0]                     # drops .audio.m4a as well
    if "_" not in stem:
        return None
    rest = stem.split("_", 1)[1]                          # after the date
    head, _, tail = rest.rpartition("_")
    if head and tail.isdigit():
        return head, int(tail)
    return rest, 0


class Index:
    def __init__(self, root: Path):
        self.files: dict[str, list[tuple[int, Path]]] = {}
        self.ffmpeg = shutil.which("ffmpeg")
        try:
            import PIL  # noqa: F401
            self.pillow = True
        except ImportError:
            self.pillow = False
            log.warning("Pillow is not installed – the bundle gets no thumbnails (pip install -e .[viewer])")
        if not root.exists():
            return
        for path in root.rglob("*"):
            if path.suffix.lower() not in IMAGE_EXT + VIDEO_EXT or ".audio." in path.name:
                continue
            parsed = _code_and_position(path)
            if parsed:
                self.files.setdefault(parsed[0], []).append((parsed[1], path))

    def thumbnail(self, code: str | None, px: int) -> bytes | None:
        if not self.pillow or not code or code not in self.files:
            return None
        candidates = sorted(self.files[code], key=lambda f: (f[1].suffix.lower() not in IMAGE_EXT, f[0]))
        for _, path in candidates:
            try:
                return self._render(path, px)
            except Exception as exc:                      # a broken file must not stop the export
                log.debug("no thumbnail from %s: %s", path, exc)
        return None

    def _render(self, path: Path, px: int) -> bytes | None:
        from PIL import Image

        if path.suffix.lower() in VIDEO_EXT:
            if not self.ffmpeg:
                return None
            frame = subprocess.run([self.ffmpeg, "-loglevel", "error", "-ss", "1", "-i", str(path), "-frames:v", "1",
                                    "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True, timeout=30)
            if frame.returncode or not frame.stdout:
                return None
            image = Image.open(io.BytesIO(frame.stdout))
        else:
            image = Image.open(path)
        image = image.convert("RGB")
        image.thumbnail((px, px))
        out = io.BytesIO()
        image.save(out, "WEBP", quality=72)
        return out.getvalue()
