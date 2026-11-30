"""Step 0 of the sentiment rating: deterministic rules for comments without words.

A third of the comments are emoji only or @mention only. The model cannot read them, but most carry a
clear signal: "❤️❤️❤️" supports the flotilla, "🤡🤡" mocks it, "🇮🇱🇮🇱" sides with Israel, and a bare
"@auswaertigesamt" answers the posts' call to tag one's government. A rule either gives the final
score (the model is not asked), a fixed base sentiment (step 1 is skipped, step 2 still decides the
target), or nothing (the comment goes through steps 1 and 2).

Scores are set in ``[comments.sentiment.rules]``; the emoji classes live here. Changing them needs a
new ``RULES_VERSION`` so that the prompt hash changes and the comments are rated again.
"""

import re
from collections import Counter
from dataclasses import dataclass

RULES_VERSION = 1

MENTION = re.compile(r"@([\w.]+)")
_FLAG = re.compile(r"[\U0001F1E6-\U0001F1FF]{2}")
# Joiners, variation selectors and skin tones change how an emoji looks, not what it means.
_MODIFIERS = re.compile("[‍︎️\U0001F3FB-\U0001F3FF]")

ISRAEL_FLAG, PALESTINE_FLAG = "🇮🇱", "🇵🇸"
EMOJI_CLASSES = {
    # support, love, applause, prayer, strength, boats
    "positive": "❤♥🧡💛💚💙💜🤍🖤🤎💖💗💓💞💕💘💝❣🫶😍🥰😘😇🤗☺😊🙂👏🙌🙏🤲💪✊👊✌🕊☮🍉🔥💯👍🫡🤝🫂"
                "🌹🌷🌻🌺🌸💐⚘✨🌟⭐💫🌈⛵🛶🚢🛳⚓🥳🎉👑💎🌱🌿🍀🫀🆓🆘📢",
    # sadness about what happens to the flotilla and to Gaza
    "sympathy": "😢😭💔🥺🥹😔😞😟😥😿🥀🩹😪☹🙁😓",
    # contempt, disgust, insults
    "hostile": "🤡💩🤮🤢🖕🐀🐖🐷🐽🐍🐑👎🙄🥱😴💤🤥👹👺☠🤦",
    # laughing at the post
    "mocking": "😂🤣😆😹😅😝😜🤪💀😏🍿",
    # anger: at the flotilla or at whoever stopped it – step 2 decides
    "anger": "😡🤬😠👿",
}
_CLASS_OF = {ch: cls for cls, chars in EMOJI_CLASSES.items() for ch in chars}

# Tagged accounts. Matched against username, full name and profile category.
_ISRAEL = re.compile(r"israel|zionis|netanyahu|knesset|tzahal|^idf", re.I)
_IN_ISRAEL = re.compile(r"(?:in|botschaft|embassy)[._]?israel$", re.I)      # e.g. germanyinisrael
# Also misspelt tags (@unitednatilns, @foreingnanddenvelopmentoffice) and accounts without a profile.
_OFFICIAL = re.compile(
    r"gov|gobierno|governo|minist|^minb|mfa|mofa|diplo|regier|kanzler|bundes|parlament|parliament|senat|kamer"
    r"|congress|presiden|prezydent|premier|embassy|botschaft|ambasciat|embajada|consul|united ?nat"
    r"|^un(?:geneva|rwa|icef|hcr|ocha|news)|criminal ?court|court of justice|^icj|^cij|ohchr|european|commission"
    r"|council|foreign|foreing|exteriores|esteri|utrikes|udenrigs|regering|itamarat|elysee|politi|partei|party"
    r"|^psoe|^spd|^cdu|^csu|labour|_mp$|senator|minister|chancellor|auswaertig|auswärtig|aussenmin|außenmin", re.I)
_MEDIA = re.compile(r"news|nyheter|bladet|msnbc|cnn|^bbc|^zdf|^ard|tagesschau|^rtl|aljazeera|reuters|guardian"
                    r"|nytimes|^nos$|tv$|_tv|tv_", re.I)
PUBLIC_MIN_FOLLOWERS = 100_000

# What a tagged account is, for the rules and as a hint in the step 2 prompt.
KIND_HINTS = {"source": "official flotilla account", "israel": "Israeli account",
              "official": "government, politics or institution", "public": "public account", "private": ""}


@dataclass
class Outcome:
    rule: str
    score: float | None = None     # final score: the model is not asked
    base: float | None = None      # step 1 skipped with this base sentiment, step 2 still asked
    skip: bool = False             # no rating (stored as skipped)


def tagged_usernames(text: str | None) -> list[str]:
    return list(dict.fromkeys(m.lower().rstrip(".") for m in MENTION.findall(text or "")))


def account_kind(username: str, user: dict | None, sources: set[str], cfg: dict) -> str:
    """source | israel | official | public | private."""
    name = username.lower()
    if name in sources or "globalsumud" in name:
        return "source"
    if name in {a.lower() for a in cfg.get("israel_accounts", ())}:
        return "israel"
    if name in {a.lower() for a in cfg.get("official_accounts", ())}:
        return "official"
    user = user or {}
    names = " ".join(filter(None, (name, user.get("full_name"))))
    if _IN_ISRAEL.search(name):
        return "official"                                                     # another country's mission
    if _ISRAEL.search(names):
        return "israel"
    if _OFFICIAL.search(" ".join(filter(None, (names, user.get("category"))))):
        return "official"
    if _MEDIA.search(name) or user.get("is_verified") or (user.get("follower_count") or 0) >= PUBLIC_MIN_FOLLOWERS:
        return "public"
    return "private"


def emoji_classes(text: str) -> Counter:
    """Counts per emoji class (plus 'israel' / 'palestine' for the flags); unknown symbols are ignored."""
    counts = Counter()
    for flag in _FLAG.findall(text):
        counts["israel" if flag == ISRAEL_FLAG else "palestine" if flag == PALESTINE_FLAG else "flag"] += 1
    for ch in _MODIFIERS.sub("", _FLAG.sub("", text)):
        if ch in _CLASS_OF:
            counts[_CLASS_OF[ch]] += 1
    return counts


def emoji_rule(c: Counter, cfg: dict) -> Outcome | None:
    """Rule for an emoji-only comment; ``None`` = mixed signals, the model decides."""
    friendly = c["positive"] or c["sympathy"] or c["palestine"]
    insulting = c["hostile"] or c["mocking"]
    if c["israel"]:
        if (c["hostile"] or c["anger"]) and not (c["positive"] or c["mocking"]):
            return Outcome("against_israel", score=-cfg["israel_flag"])       # 🖕🇮🇱
        if c["hostile"] or c["anger"]:
            return None
        return Outcome("israel_flag", score=cfg["israel_flag"])               # 🇮🇱, 🇮🇱❤️, 🇮🇱😂
    if c["palestine"] and c["hostile"] and not (c["positive"] or c["sympathy"]):
        return Outcome("against_palestine", score=cfg["hostile"])             # 🇵🇸💩
    if friendly and insulting:
        return None                                                           # 👏👏🤣🤣: sarcasm?
    if c["hostile"]:
        return Outcome("hostile", score=cfg["hostile"])
    if c["mocking"]:
        return Outcome("mocking", score=cfg["mocking"])
    if c["positive"] or c["palestine"]:
        return Outcome("positive", score=cfg["positive"])                     # also ❤️😡: upset for them
    if c["sympathy"]:
        return Outcome("sympathy", score=cfg["sympathy"])
    if c["anger"]:
        return Outcome("anger", base=cfg["anger_base"])
    return Outcome("no clear emoji", skip=True)


def apply(text: str | None, kinds: dict[str, str], cfg: dict) -> Outcome | None:
    """Step 0 for one comment. ``kinds`` maps each tagged username to its ``account_kind``.

    ``None``: the comment has words, steps 1 and 2 rate it."""
    if not cfg.get("enabled", True):
        return None
    rest = MENTION.sub("", text or "")
    if any(ch.isalpha() for ch in rest):
        return None
    c = emoji_classes(rest)
    tagged = set(kinds.values())
    if tagged & {"source", "official", "public"}:                             # @auswaertigesamt, also
        return Outcome("tag_official", score=cfg["tag_official"])             # with @b.netanyahu among them
    if "israel" in tagged:
        if (c["hostile"] or c["anger"]) and not c["positive"]:
            return Outcome("tag_against_israel", score=-cfg["tag_israel"])    # @idf 🖕
        return Outcome("tag_israel", score=cfg["tag_israel"])
    if c:
        return emoji_rule(c, cfg)
    if tagged:
        return Outcome("tag_private", score=cfg["tag_private"])               # @friend: shares the post
    return Outcome("no clear emoji", skip=True)
