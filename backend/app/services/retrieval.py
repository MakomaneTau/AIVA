import re
import unicodedata


_WORD = re.compile(r"[^\W_]+(?:\+\+|#)?")
_CONTRACTION = re.compile(r"\b(?:can|won|shan)'t\b|(?:n't|'(?:d|ll|m|re|s|ve))\b")
_STOP_WORDS = frozenset("""
    a about after again aiva all am an and any are as ask at be because been
    before being but by can could did do does doing done down during each
    either else eva even explain find first for from further get give got had
    has have having help her here hers him his how i if in into is it its just
    know last let me might more most much must my no nor not now of off okay
    on once one only or other our ours out over please really say see shall
    she should show so some still such take tell than thanks that the their
    them then there these they thing things this those through to too uh um
    under up us very want was we were what whatever when where which while
    who why will with would yes yet you your yours
""".split())


def search_terms(text: str) -> tuple[str, ...]:
    """Return ordered whole-word terms from a chat prompt or saved text."""
    normalized = unicodedata.normalize("NFKC", text).casefold().replace("’", "'")
    normalized = _CONTRACTION.sub("", normalized)
    return tuple(word for word in _WORD.findall(normalized) if word not in _STOP_WORDS)
