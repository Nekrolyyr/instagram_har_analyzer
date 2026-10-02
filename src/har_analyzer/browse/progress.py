"""``data/browse_progress.json``: which targets the automation has visited and what it saw."""

import json
import os
from datetime import datetime, timezone
from pathlib import Path

# Statuses that are not retried in later runs ("error" is, until it becomes "failed").
FINISHED = frozenset({"done", "private", "not_found", "failed"})
# A profile that ends with an error this many times is marked "failed" and not visited again.
MAX_ATTEMPTS = 2


class Progress:
    def __init__(self, path: Path):
        self.path = path
        self.users: dict[str, dict] = {}
        if path.exists():
            self.users = json.loads(path.read_text(encoding="utf-8")).get("users", {})

    def is_finished(self, user_id: str) -> bool:
        return self.users.get(user_id, {}).get("status") in FINISHED

    def record(self, user_id: str, username: str, result: dict) -> None:
        previous = self.users.get(user_id, {})
        # Records written before attempts were counted: an existing error was one attempt.
        attempts = previous.get("attempts", 1 if previous.get("status") == "error" else 0) + 1
        if result.get("status") == "error" and attempts >= MAX_ATTEMPTS:
            result = {**result, "status": "failed"}
        self.users[user_id] = {"username": username, **result, "attempts": attempts,
                               "visited_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"users": self.users}, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)
