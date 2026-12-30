"""Render external text without terminal control sequences."""

import builtins
import re

ANSI = re.compile(
    r"(?:\x1b\]|\x9d)[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c)"
    r"|\x1b[P^_].*?(?:\x1b\\|\x9c)"
    r"|(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"
    r"|\x1b[@-Z\\-_]",
    re.DOTALL,
)
CONTROLS = re.compile(
    r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u206f]"
)


def plain_text(value) -> str:
    return CONTROLS.sub("", ANSI.sub("", str(value)))


def one_line(value, limit: int = 400) -> str:
    return " ".join(plain_text(value).split())[:limit]


def safe_print(*values, **kwargs):
    kwargs["sep"] = plain_text(
        kwargs.get("sep") if kwargs.get("sep") is not None else " "
    )
    kwargs["end"] = plain_text(
        kwargs.get("end") if kwargs.get("end") is not None else "\n"
    )
    builtins.print(*(plain_text(value) for value in values), **kwargs)
