"""Media files: one image or video per post / carousel item, downloaded from fresh CDN URLs."""

import logging
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from .urls import media_resources

log = logging.getLogger(__name__)

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:140.0) Gecko/20100101 Firefox/140.0"
VIDEO_ROLES = ("video", "dash_video", "dash_audio")


@dataclass
class Item:
    """One file to save: the post itself (position 0) or one carousel item (1..n)."""
    media_pk: str
    position: int
    code: str | None
    owner: str
    taken_at: int | None
    resources: list[dict] = field(default_factory=list)

    @property
    def is_video(self) -> bool:
        return any(r["role"] in VIDEO_ROLES for r in self.resources)

    def stem(self) -> str:
        day = datetime.fromtimestamp(self.taken_at, timezone.utc).strftime("%Y-%m-%d") if self.taken_at else "undated"
        suffix = f"_{self.position}" if self.position else ""
        return f"{day}_{self.code or self.media_pk}{suffix}"

    def best(self, role: str) -> list[dict]:
        """Resources of a role, best quality first."""
        found = [r for r in self.resources if r["role"] == role]
        return sorted(found, key=lambda r: ((r.get("width") or 0) * (r.get("height") or 0), r.get("bandwidth") or 0),
                      reverse=True)


def items_from_media(obj: dict, media_pk: str, code: str | None, owner: str, taken_at: int | None) -> list[Item]:
    """The items of a media object (``XDTMediaDict`` / media info) with its current URLs."""
    by_position: dict[int, Item] = {}
    for res in media_resources(obj):
        by_position.setdefault(res["position"], Item(media_pk, res["position"], code, owner, taken_at)) \
            .resources.append(res)
    return [by_position[p] for p in sorted(by_position)]


def safe_name(name: str) -> str:
    return "".join(c if c.isalnum() or c in "._-" else "_" for c in name) or "unknown"


def image_ext(res: dict) -> str:
    ext = os.path.splitext(urlsplit(res["url"]).path)[1].lower()
    stp = res["cdn_key"].partition("?stp=")[2]
    if "dst-jpg" in stp:
        return ".jpg"
    if "dst-webp" in stp:
        return ".webp"
    return ext if ext in (".jpg", ".jpeg", ".png", ".webp", ".heic") else ".jpg"


def existing(out_dir: Path, item: Item) -> Path | None:
    if not out_dir.exists():
        return None
    for p in out_dir.glob(item.stem() + ".*"):
        if not p.name.endswith((".tmp", ".part", ".audio.m4a")) and ".tmp." not in p.name:
            return p
    return None


class Expired(Exception):
    pass


def fetch(url: str, timeout: float) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Referer": "https://www.instagram.com/"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        body = e.read()[:100].decode("utf-8", "replace").strip()
        if "expired" in body.lower():
            raise Expired(body) from None
        raise


def write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


class Muxer:
    def __init__(self, ffmpeg: str | None):
        self.ffmpeg = ffmpeg or shutil.which("ffmpeg")
        self.warned = False

    def save(self, video: Path, audio: Path | None, out: Path) -> tuple[list[Path], str]:
        """Combine a DASH video and audio track into ``out``. Returns the files written and a note."""
        out.parent.mkdir(parents=True, exist_ok=True)
        if audio is None:
            shutil.move(video, out)
            return [out], ""
        if self.ffmpeg:
            tmp = out.with_name(out.stem + ".tmp" + out.suffix)
            cmd = [self.ffmpeg, "-y", "-loglevel", "error", "-i", str(video), "-i", str(audio),
                   "-map", "0:v:0", "-map", "1:a:0", "-c", "copy", "-movflags", "+faststart", str(tmp)]
            result = subprocess.run(cmd, capture_output=True, text=True)
            if result.returncode == 0:
                os.replace(tmp, out)
                video.unlink(missing_ok=True)
                audio.unlink(missing_ok=True)
                return [out], ""
            tmp.unlink(missing_ok=True)
            log.warning("ffmpeg failed for %s: %s", out.name, result.stderr.strip()[:200])
        elif not self.warned:
            self.warned = True
            log.warning("ffmpeg not found – videos are saved as <name>.mp4 (no sound) plus <name>.audio.m4a. "
                        "Install it (winget install Gyan.FFmpeg) or pass --ffmpeg PATH to get one file.")
        audio_out = out.with_name(out.stem + ".audio.m4a")
        shutil.move(video, out)
        shutil.move(audio, audio_out)
        return [out, audio_out], "video and audio saved separately"


def save_item(item: Item, out_dir: Path, muxer: Muxer, timeout: float, pause) -> tuple[Path | None, str]:
    """Download one item from its URLs. Returns (file, note); without a file the note says why.

    ``pause`` is called after every request (not for URLs that are known to be expired).
    """
    def get(res: dict) -> bytes:
        if res.get("expires_at") and res["expires_at"] < time.time():
            raise Expired("URL signature expired")      # no request needed
        try:
            return fetch(res["url"], timeout)
        finally:
            pause()

    try:
        if not item.is_video:
            candidates = item.best("image")[:1]
            if not candidates:
                return None, "no image URL"
            data = get(candidates[0])
            out = out_dir / (item.stem() + image_ext(candidates[0]))
            write_atomic(out, data)
            return out, ""
        out = out_dir / (item.stem() + ".mp4")
        progressive = item.best("video")[:1]
        if progressive:                  # one file with sound
            write_atomic(out, get(progressive[0]))
            return out, ""
        video, audio = item.best("dash_video")[:1], item.best("dash_audio")[:1]
        if not video:
            return None, "no video URL"
        parts = []
        for res, suffix in ((video[0], ".v.part"), *(((audio[0], ".a.part"),) if audio else ())):
            part = out.with_name(out.stem + suffix)
            write_atomic(part, get(res))
            parts.append(part)
        files, note = muxer.save(parts[0], parts[1] if len(parts) > 1 else None, out)
        return files[0], note
    except Expired as e:
        return None, str(e)
    except (urllib.error.URLError, OSError) as e:
        return None, str(e)
