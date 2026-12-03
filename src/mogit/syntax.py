"""Per-line code highlighting in the active theme's colours."""

from __future__ import annotations

from functools import lru_cache

from pygments.lexer import Lexer
from pygments.lexers import get_lexer_for_filename
from pygments.token import Comment, Keyword, Name, Number, Operator, String, Token
from pygments.util import ClassNotFound
from rich.style import Style
from rich.text import Text

from . import palette as p


@lru_cache(maxsize=128)
def lexer_for(path: str) -> Lexer | None:
    try:
        return get_lexer_for_filename(path, stripnl=False, stripall=False, ensurenl=False)
    except ClassNotFound:
        return None


@lru_cache(maxsize=256)
def _style(token: type, theme: str) -> Style | None:
    if token in Comment:
        return Style(color=p.FAINT, italic=True)
    if token in Keyword:
        return Style(color=p.PURPLE)
    if token in String:
        return Style(color=p.GREEN)
    if token in Number:
        return Style(color=p.ORANGE)
    if token in Name.Decorator:
        return Style(color=p.ORANGE)
    if token in Name.Function or token in Name.Class:
        return Style(color=p.BLUE)
    if token in Name.Builtin or token in Operator:
        return Style(color=p.CYAN)
    if token in Name.Tag:
        return Style(color=p.RED)
    if token in Name.Attribute:
        return Style(color=p.YELLOW)
    return None


@lru_cache(maxsize=20000)
def _highlight(line: str, path: str, theme: str) -> Text:
    lexer = lexer_for(path)
    text = Text(no_wrap=True)
    if lexer is None or len(line) > 1000:
        text.append(line)
        return text
    for token, value in lexer.get_tokens(line):
        if token is Token.Text.Whitespace and value == "\n":
            continue
        text.append(value.replace("\n", ""), _style(token, theme))
    return text


def highlight(line: str, path: str) -> Text:
    """``line`` coloured by the lexer for ``path``; a fresh copy the caller may restyle."""
    return _highlight(line.expandtabs(4), path, p.current).copy()
