"""Texts in rules, with the two signs that stand for something else.

    REFUND        exactly this text
    REFUND%       starts with it             (% is any text, also none)
    %REFUND       ends with it
    %REFUND%      has it anywhere
    REFUND%UK     starts with REFUND and ends with UK
    REF*ND        * is any single character

Capitals and extra spaces never matter.
"""
import re
from dataclasses import dataclass
from functools import lru_cache

from .values import norm

HELP = [
    ("REFUND", "exactly this text"), ("REFUND%", "starts with it"), ("%REFUND", "ends with it"), ("%REFUND%", "has it anywhere"),
    ("REFUND%UK", "starts with REFUND and ends with UK"), ("REF*ND", "* is any single character"),
]


@dataclass(frozen=True)
class Pattern:
    text: str    # normalised, as rules are compared with each other
    kind: str    # exact, start (only a % at the end) or other
    size: int    # letters that have to be there: the more, the closer the rule is to the line
    start: str   # for exact and start: what the line has to begin with


@lru_cache(maxsize=50_000)
def parse(text) -> Pattern:
    text = re.sub(r"%+", "%", norm(text))
    size = sum(c not in "%*" for c in text)
    if "%" not in text and "*" not in text:
        return Pattern(text, "exact", size, text)
    if text.endswith("%") and "%" not in text[:-1] and "*" not in text:
        return Pattern(text, "start", size, text[:-1])
    return Pattern(text, "other", size, "")


def like(text):
    """The same pattern for SQL's LIKE, with \\ as its escape sign."""
    return parse(text).text.replace("\\", "\\\\").replace("_", r"\_").replace("*", "_")
