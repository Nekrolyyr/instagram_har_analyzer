"""Stream entries from (potentially very large) HAR files without loading them fully."""

from pathlib import Path
from typing import Iterator

import ijson


def iter_entries(path: Path) -> Iterator[tuple[int, dict]]:
    with path.open("rb") as fh:
        for index, entry in enumerate(ijson.items(fh, "log.entries.item", use_float=True)):
            yield index, entry
