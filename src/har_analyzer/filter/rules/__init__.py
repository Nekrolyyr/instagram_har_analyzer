"""The ruleset. Order matters: drop rules first, then keep rules; first match wins."""

from ..rule import Rule
from . import context, drop, media, profile, social

DROP_RULES: list[Rule] = drop.RULES
KEEP_RULES: list[Rule] = profile.RULES + media.RULES + social.RULES + context.RULES
ALL_RULES: list[Rule] = DROP_RULES + KEEP_RULES
RULES_BY_ID: dict[str, Rule] = {r.id: r for r in ALL_RULES}
