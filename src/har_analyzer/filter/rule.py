"""Declarative filter rules.

A rule is matched against a frame by api kind, exact api names and/or a regex, plus an
optional predicate on the frame. Each rule carries a human readable label so the ruleset
can be reviewed and adjusted without reading engine code.
"""

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Literal

from ..frames.model import Frame


class Category(str, Enum):
    PROFILE = "profile"
    FOLLOWERS = "followers"
    FOLLOWING = "following"
    MEDIA = "media"
    COMMENTS = "comments"
    LIKERS = "likers"
    REPOSTS = "reposts"
    CONTEXT = "context"
    NOISE = "noise"


@dataclass(frozen=True)
class Rule:
    id: str
    label: str
    category: Category
    action: Literal["keep", "drop"]
    api_kind: str | None = None
    api_names: frozenset[str] = field(default_factory=frozenset)
    api_name_regex: str | None = None
    predicate: Callable[[Frame], bool] | None = None
    enabled: bool = True

    def matches(self, frame: Frame) -> bool:
        """Match regardless of ``enabled``; the engine turns disabled matches into drops."""
        if self.api_kind and frame.api_kind != self.api_kind:
            return False
        name_rules = bool(self.api_names) or bool(self.api_name_regex)
        if name_rules:
            by_name = frame.api_name in self.api_names
            by_regex = bool(self.api_name_regex and re.search(self.api_name_regex, frame.api_name))
            if not (by_name or by_regex):
                return False
        if self.predicate and not self.predicate(frame):
            return False
        return True


def keep(id: str, label: str, category: Category, *names: str, **kwargs) -> Rule:
    return Rule(id=id, label=label, category=category, action="keep", api_names=frozenset(names), **kwargs)


def drop(id: str, label: str, *names: str, category: Category = Category.NOISE, **kwargs) -> Rule:
    return Rule(id=id, label=label, category=category, action="drop", api_names=frozenset(names), **kwargs)
