"""
S-expression tokenizer and parser for KiCad .kicad_sch files.
Wraps the parsing behind a stable interface so the backend can be swapped.
"""
from __future__ import annotations

import re
from typing import Any


def tokenize(text: str) -> list[str]:
    """Tokenize an S-expression string into a flat list of tokens."""
    tokens: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c in ' \t\n\r':
            i += 1
        elif c == '(':
            tokens.append('(')
            i += 1
        elif c == ')':
            tokens.append(')')
            i += 1
        elif c == '"':
            # Quoted string
            j = i + 1
            parts = []
            while j < n:
                if text[j] == '\\' and j + 1 < n:
                    parts.append(text[j + 1])
                    j += 2
                elif text[j] == '"':
                    break
                else:
                    parts.append(text[j])
                    j += 1
            tokens.append('"' + ''.join(parts) + '"')
            i = j + 1
        else:
            # Unquoted atom
            j = i
            while j < n and text[j] not in ' \t\n\r()':
                j += 1
            tokens.append(text[i:j])
            i = j
    return tokens


def parse_sexpr(text: str) -> Any:
    """Parse an S-expression string into nested Python lists."""
    tokens = tokenize(text)
    pos = [0]  # mutable index

    def _parse():
        if pos[0] >= len(tokens):
            return None
        tok = tokens[pos[0]]
        if tok == '(':
            pos[0] += 1
            lst = []
            while pos[0] < len(tokens) and tokens[pos[0]] != ')':
                lst.append(_parse())
            if pos[0] < len(tokens):
                pos[0] += 1  # consume ')'
            return lst
        else:
            pos[0] += 1
            # Unquote strings
            if tok.startswith('"') and tok.endswith('"'):
                return tok[1:-1]
            # Try numeric
            try:
                return int(tok)
            except ValueError:
                try:
                    return float(tok)
                except ValueError:
                    return tok

    result = _parse()
    return result


def find_all(sexpr: list, tag: str) -> list[list]:
    """Find all sub-expressions starting with the given tag."""
    results = []
    if isinstance(sexpr, list):
        if len(sexpr) > 0 and sexpr[0] == tag:
            results.append(sexpr)
        for item in sexpr:
            if isinstance(item, list):
                results.extend(find_all(item, tag))
    return results


def find_one(sexpr: list, tag: str) -> list | None:
    """Find the first sub-expression starting with the given tag."""
    if isinstance(sexpr, list):
        for item in sexpr:
            if isinstance(item, list) and len(item) > 0 and item[0] == tag:
                return item
        # Deeper search
        for item in sexpr:
            if isinstance(item, list):
                result = find_one(item, tag)
                if result:
                    return result
    return None


def get_property(sexpr: list, name: str) -> str | None:
    """Get a property value from a symbol's property list."""
    for item in sexpr:
        if isinstance(item, list) and len(item) >= 3 and item[0] == 'property':
            if item[1] == name:
                return str(item[2])
    return None
