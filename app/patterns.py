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
    clue: str    # for other: three letters every match contains, to skip most rules quickly
    regex: re.Pattern | None

    def fits(self, normalised):
        if self.kind == "other":
            return self.regex.fullmatch(normalised) is not None
        return normalised == self.start if self.kind == "exact" else normalised.startswith(self.start)


@lru_cache(maxsize=50_000)
def parse(text) -> Pattern:
    text = re.sub(r"%+", "%", norm(text))
    runs = [r for r in re.split(r"[%*]", text) if r]
    size = sum(map(len, runs))
    if "%" not in text and "*" not in text:
        return Pattern(text, "exact", size, text, "", None)
    if text.endswith("%") and "%" not in text[:-1] and "*" not in text:
        return Pattern(text, "start", size, text[:-1], "", None)
    longest = max(runs, key=len, default="")
    regex = re.compile("".join({"%": ".*", "*": "."}.get(c) or re.escape(c) for c in text), re.DOTALL)
    return Pattern(text, "other", size, "", longest[:3] if len(longest) >= 3 else "", regex)
