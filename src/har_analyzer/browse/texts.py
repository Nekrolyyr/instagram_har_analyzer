"""UI texts the automation looks for, German and English. Matched lower-case as substrings."""

# Words after the numbers in the profile stats row ("1.698 Beiträge", "2,9 Mio. Follower",
# "1.220 Gefolgt"). The follower / following entries are found by these texts because their
# links have href="#".
STAT_WORDS = {
    "posts": ("beiträge", "beitrag", "posts", "post"),
    "followers": ("follower", "followers"),
    "following": ("gefolgt", "following"),
}
# Heading of the follow list dialog.
LIST_TITLES = ("follower", "followers", "gefolgt", "following")
PRIVATE = ("dieses konto ist privat", "this account is private")
# Heading of the lock-icon notice on private profiles (2026-10 layout), followed by "Folge ihm,
# um Fotos und Videos sehen zu können." Matched as the whole text of one span.
PRIVATE_NOTICE = ("dieses profil ist privat", "this profile is private") + PRIVATE
NOT_FOUND = ("diese seite ist leider nicht verfügbar", "sorry, this page isn't available",
             "profil ist nicht verfügbar", "profile isn't available")
# Shown in a dialog when Instagram throttles or blocks actions.
BLOCKED = ("versuche es später noch einmal", "try again later",
           "wir schränken bestimmte aktivitäten ein", "we restrict certain activity",
           "bitte warte einige minuten", "please wait a few minutes")
# Heading in a follow list after the last real entry; rows below it are suggestions.
SUGGESTIONS = ("vorschläge für dich", "vorgeschlagen für dich", "suggested for you")
# Button that may replace infinite scrolling in limited follower lists (checked in phase 0).
SEE_MORE = ("mehr anzeigen", "alle ansehen", "see more", "see all")
CLOSE_LABELS = ("schließen", "close")
LOADING_LABELS = ("wird geladen", "lädt", "loading")


def normalize(text: str | None) -> str:
    return (text or "").replace("\u2019", "'").lower()


def contains_any(text: str | None, needles: tuple[str, ...]) -> bool:
    text = normalize(text)
    return any(n in text for n in needles)
