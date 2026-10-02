"""``data/browse_progress.json``: which targets the automation has visited and what it saw."""

import json
import os
from datetime import datetime, timezone
from pathlib import Path

# Statuses that are not retried in later runs ("error" is).
FINISHED = frozenset({"done", "private", "not_found"})


class Progress:
    def __init__(self, path: Path):
        self.path = path
        self.users: dict[str, dict] = {}
        if path.exists():
            self.users = json.loads(path.read_text(encoding="utf-8")).get("users", {})

    def is_finished(self, user_id: str) -> bool:
        return self.users.get(user_id, {}).get("status") in FINISHED

    def record(self, user_id: str, username: str, result: dict) -> None:
        self.users[user_id] = {"username": username, **result,
                               "visited_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"users": self.users}, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)
