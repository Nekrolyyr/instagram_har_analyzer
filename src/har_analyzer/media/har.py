"""HAR fallback of ``har-analyzer media``: rebuild files from the bodies in the HAR files.

The ingest media converter (``ingest.media_index``) indexes every media body by file, byte range
and HAR entry. Here the ranges of one file are read back from ``source/*.har`` (one pass per HAR
file) and joined. Network Logger keeps no image bodies, and a video is only there if it was
played, so this only helps for videos.
"""

import base64
import hashlib
import logging
import os
import shutil
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from ..common.db import connect
from ..config import Paths
from ..ingest.har_reader import iter_entries
from ..ingest.media_index import create_tables, index_missing
from .files import Item, Muxer, image_ext, safe_name

log = logging.getLogger(__name__)


@dataclass
class Track:
    """One file (image, progressive video or DASH track) and its indexed byte ranges."""
    res: dict
    segments: list = field(default_factory=list)   # rows of media_segments

    @property
    def total(self) -> int | None:
        sizes = [s["total_size"] for s in self.segments if s["total_size"]]
        return self.res.get("content_length") or (max(sizes) if sizes else None)

    @property
    def covered(self) -> int:
        """Number of bytes available without a gap from the start of the file."""
        end = 0
        for s in sorted(self.segments, key=lambda s: s["byte_start"]):
            if s["byte_start"] > end:
                break
            end = max(end, s["byte_end"] + 1)
        return end

    @property
    def complete(self) -> bool:
        if not self.segments:
            return False
        total = self.total
        if total:
            return self.covered >= total
        return self.covered == max(s["byte_end"] for s in self.segments) + 1


def tracks(frames, item: Item, role: str) -> list[Track]:
    found = []
    for res in item.best(role):
        segs = frames.execute("SELECT * FROM media_segments WHERE cdn_key = ?", (res["cdn_key"],)).fetchall()
        if segs:
            found.append(Track(res, segs))
    return found


def pick(found: list[Track], partial: bool) -> Track | None:
    """The best complete track (``found`` is ordered best quality first), else the longest part."""
    for t in found:
        if t.complete:
            return t
    return max(found, key=lambda t: t.covered) if partial and found else None


def plan_har(frames, item: Item, partial: bool) -> tuple[dict | None, str]:
    """{"kind": image|video|dash, "tracks": [...]} for the HAR fallback, or (None, why not)."""
    if not item.is_video:
        t = pick(tracks(frames, item, "image"), partial=False)
        return ({"kind": "image", "tracks": [t]}, "") if t else (None, "image not in the HAR "
                                                                   "(Network Logger keeps no image bodies)")
    progressive = pick(tracks(frames, item, "video"), partial=False)
    if progressive:
        return {"kind": "video", "tracks": [progressive]}, ""
    video_found = tracks(frames, item, "dash_video")
    video = pick(video_found, partial)
    if video is None:
        if video_found:
            best = max(video_found, key=lambda t: t.covered)
            return None, f"video only partly in the HAR ({best.covered}/{best.total or '?'} bytes; --partial saves it)"
        return None, "video not in the HAR (not played during the capture)"
    audio = pick(tracks(frames, item, "dash_audio"), partial)
    note = "" if video.complete else f"partial: {video.covered}/{video.total or '?'} bytes"
    return {"kind": "dash", "tracks": [video] + ([audio] if audio else []), "note": note}, ""


def part_path(parts_dir: Path, key: str) -> Path:
    return parts_dir / (hashlib.sha1(key.encode("utf-8")).hexdigest() + ".part")


def extract_segments(paths: Paths, plans: list[dict], parts_dir: Path) -> None:
    """Read the planned byte ranges from the HAR files (one pass per file) into part files."""
    wanted: dict[str, dict[int, list[tuple[str, int]]]] = defaultdict(lambda: defaultdict(list))
    for plan in plans:
        for track in plan["tracks"]:
            for s in track.segments:
                wanted[s["source_file"]][s["source_entry_index"]].append((track.res["cdn_key"], s["byte_start"]))
    parts_dir.mkdir(parents=True, exist_ok=True)
    for i, (name, entries) in enumerate(sorted(wanted.items()), 1):
        path = paths.source / name
        if not path.exists():
            log.warning("%s is no longer in %s – its media segments are skipped", name, paths.source)
            continue
        log.info("[%d/%d] reading %d media segments from %s", i, len(wanted), len(entries), name)
        last = max(entries)
        for index, entry in iter_entries(path):
            if index in entries:
                body = base64.b64decode((entry.get("response") or {}).get("content", {}).get("text") or "")
                for key, start in entries[index]:
                    part = part_path(parts_dir, key)
                    with part.open("r+b" if part.exists() else "wb") as fh:
                        fh.seek(start)
                        fh.write(body)
            if index >= last:
                break


def finish_har(plan: dict, item: Item, out_dir: Path, parts_dir: Path, muxer: Muxer) -> tuple[Path, str]:
    files = []
    for track in plan["tracks"]:
        part = part_path(parts_dir, track.res["cdn_key"])
        size = min(track.covered, track.total or track.covered)
        tmp = part.with_suffix(f".{item.media_pk}_{item.position}_{track.res['role']}")
        with part.open("rb") as src, tmp.open("wb") as dst:
            dst.write(src.read(size))
        files.append(tmp)
    if plan["kind"] == "image":
        out = out_dir / (item.stem() + image_ext(plan["tracks"][0].res))
    else:
        out = out_dir / (item.stem() + ".mp4")
    if plan["kind"] == "dash":
        written, note = muxer.save(files[0], files[1] if len(files) > 1 else None, out)
        notes = [n for n in (plan.get("note"), note, "" if len(files) > 1 else "no audio track in the HAR") if n]
        return written[0], "; ".join(notes)
    out.parent.mkdir(parents=True, exist_ok=True)
    os.replace(files[0], out)
    return out, ""


def rebuild(paths: Paths, items: list[Item], root: Path, muxer: Muxer, record, partial: bool = False,
            index: bool = True) -> None:
    """Save ``items`` from the HAR files. ``record(item, status, file, note)`` gets every result."""
    frames = connect(paths.frames_db)
    create_tables(frames)
    if index:
        index_missing(frames, sorted(paths.source.glob("*.har")))
    plans = []
    for item in items:
        plan, why = plan_har(frames, item, partial)
        if plan:
            plans.append((item, plan))
        else:
            record(item, "missing", None, why)
    frames.close()
    if not plans:
        return
    parts_dir = root / ".parts"
    try:
        extract_segments(paths, [p for _, p in plans], parts_dir)
        for item, plan in plans:
            try:
                file, note = finish_har(plan, item, root / safe_name(item.owner), parts_dir, muxer)
            except OSError as e:
                record(item, "missing", None, f"HAR: {e}")
                continue
            log.info("%s: rebuilt from the HAR%s", file.name, f" ({note})" if note else "")
            record(item, "har_partial" if plan.get("note") else "har", file, note)
    finally:
        shutil.rmtree(parts_dir, ignore_errors=True)
