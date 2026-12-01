"""Spreadsheet formula-injection guard for exported text cells.

A spreadsheet treats a cell that starts with ``=``, ``+``, ``-`` or ``@`` as a
formula, and some also act on a leading tab or carriage return. A record value
such as ``=HYPERLINK("http://example.test","x")`` would then run when the file
is opened. :func:`neutralize_formula` prefixes such text with a single quote so
the cell holds text (OWASP "CSV injection"). Numbers are never passed through
it, so ``-5`` stays a number.
"""

from __future__ import annotations

#: First characters that make a spreadsheet read a cell as a formula.
FORMULA_PREFIXES: tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r")


def neutralize_formula(text: str) -> str:
    """Return ``text`` prefixed with ``'`` when it starts with a formula character."""
    if text.startswith(FORMULA_PREFIXES):
        return f"'{text}"
    return text
