"""The downloaded media next to the bundle, for the viewer: ``<bundle dir>/media/<media_pk>_<position>.<ext>``.

Files are named after the media id in the bundle (hashed for anonymised posts), so no username or
shortcode ends up in a path. They are hard links to ``data/media`` where possible, copies otherwise.
Videos that were saved as ``.mp4`` plus ``.audio.m4a`` are combined with ffmpeg; without ffmpeg both
files are exported and the viewer plays them together. Files that are already up to date are kept.
"""

import logging
import os
import shutil
import subprocess
from pathlib import Path

from ..media.files import safe_name
from .thumbnails import IMAGE_EXT, VIDEO_EXT, Index

log = logging.getLogger(__name__)


def _up_to_date(dest: Path, *sources: Path) -> bool:
    return dest.exists() and dest.stat().st_mtime >= max(s.stat().st_mtime for s in sources)


class Exporter:
    def __init__(self, index: Index, out_dir: Path):
        self.index = index
        self.dir = out_dir
        self.written = 0

    def export(self, code: str | None, media_pk: str) -> list[tuple]:
        """Rows ``(media_pk, position, kind, file, audio)`` of the post's files."""
        by_position: dict[int, Path] = {}
        for position, path in sorted(self.index.files.get(code or "", []),
                                     key=lambda f: (f[0], f[1].suffix.lower() not in VIDEO_EXT, f[1].name)):
            by_position.setdefault(position, path)          # one file per item, the video before its cover
        rows = []
        for position, src in sorted(by_position.items()):
            ext = src.suffix.lower()
            if ext not in IMAGE_EXT + VIDEO_EXT:
                continue
            name = f"{safe_name(media_pk)}_{position}{ext}"
            audio = None
            audio_src = src.with_name(src.name.split(".", 1)[0] + ".audio.m4a")
            try:
                if ext in VIDEO_EXT and audio_src.exists():
                    if not self._mux(src, audio_src, self.dir / name):
                        self._link(src, self.dir / name)
                        audio = f"{safe_name(media_pk)}_{position}.audio.m4a"
                        self._link(audio_src, self.dir / audio)
                else:
                    self._link(src, self.dir / name)
            except OSError as exc:                         # a broken file must not stop the export
                log.warning("media file %s not exported: %s", src, exc)
                continue
            rows.append((media_pk, position, "video" if ext in VIDEO_EXT else "image", name, audio))
        return rows

    def _link(self, src: Path, dest: Path) -> None:
        if _up_to_date(dest, src):
            return
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.unlink(missing_ok=True)
        try:
            os.link(src, dest)
        except OSError:
            shutil.copy2(src, dest)
        self.written += 1

    def _mux(self, video: Path, audio: Path, dest: Path) -> bool:
        if not self.index.ffmpeg:
            return False
        if _up_to_date(dest, video, audio):
            return True
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.stem + ".tmp" + dest.suffix)
        result = subprocess.run([self.index.ffmpeg, "-y", "-loglevel", "error", "-i", str(video), "-i", str(audio),
                                 "-map", "0:v:0", "-map", "1:a:0", "-c", "copy", "-movflags", "+faststart", str(tmp)],
                                capture_output=True, text=True)
        if result.returncode:
            tmp.unlink(missing_ok=True)
            log.warning("ffmpeg failed for %s: %s", video.name, result.stderr.strip()[:200])
            return False
        os.replace(tmp, dest)
        self.written += 1
        return True
