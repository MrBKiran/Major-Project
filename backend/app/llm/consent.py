"""
Did the owner agree to book? Decided here, by rules, for the call flow and the typed chat.

A booking is made on this answer alone, so the rule is strict: EVERY word of the reply must
belong to agreement, and at least one must actually say yes. Matching phrases inside a longer
sentence is what booked on "why is the oil pressure low?" ("sure" is inside "pressure").
A language model may read a reply as agreement, but it cannot book on that reading.
"""

from __future__ import annotations

import re

_YES = {"yes", "yeah", "yep", "yup", "sure", "confirm", "confirmed", "haan", "han", "bilkul",
        "absolutely", "proceed"}
_BOOK_PHRASES = ("book it", "book that", "book the slot", "please book", "ok book", "go ahead",
                 "do it", "book kar do", "book kar")
# Words that may surround a yes without changing it. Anything outside both sets (a "not", a
# "but", a "what", a day the owner would prefer) means this is not a plain yes.
_FILLER = {"please", "go", "ahead", "do", "it", "book", "that", "the", "slot", "ok", "okay", "now",
           "thanks", "thank", "you", "and", "sir", "ji", "bhai", "hai", "theek", "thik", "kar", "lets",
           "let's", "then", "so", "me", "for", "works", "sounds", "good", "fine", "great"}


def is_agreement(utterance: str) -> bool:
    """A short, unambiguous yes and nothing else. "ok" or "thanks" alone is not one."""
    message = (utterance or "").strip().lower().replace("’", "'")
    if "?" in message:
        return False
    words = [w for w in re.split(r"[\s.,!;:…()\"\-—–]+", message) if w]
    if not words or len(words) > 8 or any(w not in _YES and w not in _FILLER for w in words):
        return False
    said = f" {' '.join(words)} "
    return any(w in _YES for w in words) or any(f" {p} " in said for p in _BOOK_PHRASES)
