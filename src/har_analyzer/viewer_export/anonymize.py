"""Anonymisation of small accounts in the viewer bundle.

Accounts with fewer followers than a threshold (and accounts without a known follower count) lose their
user id, username, full name and biography: ids become salted hashes, usernames ``u_<hash>``. @mentions of
such accounts in comment texts, captions and community labels are replaced the same way, and so are
mentions of accounts that are not in the dataset (their follower count is unknown). Posts with an
anonymised author lose their shortcode and get a hashed media id, since both lead back to the author.

The salt is kept in ``data/viewer_anonymize.salt`` so the hashes stay the same across exports
(``--reuse-layout``, media groups saved in the viewer). It must not be published.
"""

import re
import secrets
from pathlib import Path

from ..restructure.export import Pseudonymizer

MENTION = re.compile(r"(?<![\w.])@([A-Za-z0-9._]{1,30})")


def load_salt(path: Path) -> str:
    if path.exists():
        return path.read_text(encoding="utf-8").strip()
    path.parent.mkdir(parents=True, exist_ok=True)
    salt = secrets.token_hex(16)
    path.write_text(salt + "\n", encoding="utf-8")
    return salt


class Anonymizer:
    def __init__(self, users: dict[str, dict], below: int, salt: str,
                 known_names: dict[str, str] | None = None):
        """``users``: user_id → row with ``follower_count``; ``known_names``: lower-case username (current or
        earlier) → user_id, for mentions."""
        self.below = below
        self.hash = Pseudonymizer(salt)
        self.hidden = {u for u, r in users.items() if (r.get("follower_count") or 0) < below}
        self.public = set(users) - self.hidden
        self.names = known_names or {}

    def hides(self, user_id: str | None) -> bool:
        return user_id is not None and user_id not in self.public

    def user_id(self, user_id: str | None) -> str | None:
        return self.hash(user_id) if self.hides(user_id) else user_id

    def username(self, user_id: str | None, name: str | None) -> str | None:
        if not self.hides(user_id):
            return name
        return "u_" + self.hash(user_id)[:10]

    def handle(self, name: str) -> str:
        """A username as it appears in texts and community labels."""
        user_id = self.names.get(name.lower())
        if user_id is None:
            return "u_" + self.hash("@" + name.lower())[:10]
        return self.username(user_id, name)

    def text(self, value: str | None) -> str | None:
        if not value:
            return value

        def replace(m: re.Match) -> str:
            name = m.group(1).rstrip(".")
            return "@" + self.handle(name) + m.group(1)[len(name):]

        return MENTION.sub(replace, value)

    def media_pk(self, media_pk: str, authors: set[str]) -> str:
        """Posts without a known author count as anonymised."""
        return "m_" + self.hash(media_pk) if not authors or any(self.hides(a) for a in authors) else media_pk
