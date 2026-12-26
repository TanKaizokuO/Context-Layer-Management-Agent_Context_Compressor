"""Replace likely secrets before the store writes them. Best effort, not a guarantee.

It knows private-key blocks, some token prefixes and `password=` style pairs. A secret in any
other shape is written as it is, and ordinary text of one of these shapes is replaced.
"""

from __future__ import annotations

import re

REDACTED = "[REDACTED]"

_KEY_MARK = r"[A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----"
# A block with no END line is cut to the end of the text.
_PRIVATE_KEY = re.compile(rf"-----BEGIN {_KEY_MARK}.*?(?:-----END {_KEY_MARK}|\Z)", re.DOTALL)

# Each match must start a run of token characters. A `\b` would let a long run of `eyJ-eyJ-...`
# start a match at every hyphen, which takes quadratic time.
_TOKEN = re.compile(
    r"(?<![A-Za-z0-9_-])(?:"
    r"sk-[A-Za-z0-9_-]{16,}"  # Anthropic, OpenAI
    r"|gh[pousr]_[A-Za-z0-9]{16,}"  # GitHub
    r"|github_pat_[A-Za-z0-9_]{22,}"
    r"|glpat-[A-Za-z0-9_-]{16,}"  # GitLab
    r"|xox[abprs]-[A-Za-z0-9-]{10,}"  # Slack
    r"|(?:AKIA|ASIA)[0-9A-Z]{16}"  # AWS access key id
    r"|AIza[A-Za-z0-9_-]{30,}"  # Google API key
    r"|hf_[A-Za-z0-9]{20,}"  # Hugging Face
    r"|npm_[A-Za-z0-9]{30,}"
    r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"  # JSON web token
    r")"
)

# Group 1 is the key and the separator, which stay.
_PAIR = re.compile(
    r"((?:password|passwd|pwd|token|secret(?:[_-]?(?:access[_-]?)?key)?|api[_-]?key)"
    r"""["']?[ \t]*[=:][ \t]*)"""
    # An earlier `[REDACTED]` comes before the last branch, so a second pass changes nothing.
    r"""(?:"[^"\n]*"|'[^'\n]*'|\[REDACTED\]|["']?[^\s"']+)""",
    re.IGNORECASE,
)


def scrub(text: str) -> str:
    """`text` with likely secrets replaced by `[REDACTED]`."""
    text = _PRIVATE_KEY.sub(REDACTED, text)
    text = _TOKEN.sub(REDACTED, text)
    return _PAIR.sub(rf"\1{REDACTED}", text)
