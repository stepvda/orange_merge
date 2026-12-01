"""Geography codes on opportunity spaces (2026-12-01 content review).

A space lists ISO 3166-1 alpha-2 codes, plus "EU" for the Union as a whole.
"EU" together with EU member states says the same thing twice and reads as a
mistake ("EU, FR, NL"), so the rule is: if EU is listed, no member state is.
Countries outside the Union (GB, CH, NO, US ...) stay.

The filter keeps working: `expand` turns "EU" back into its member states, so
a space tagged EU still appears for a reader filtering on France.
"""

from __future__ import annotations

from typing import Iterable

EU = "EU"

#: The 27 member states. Greece appears as both GR (ISO) and EL (EU usage).
EU_MEMBER_STATES = frozenset({
    "AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR", "DE", "GR", "EL", "HU", "IE",
    "IT", "LV", "LT", "LU", "MT", "NL", "PL", "PT", "RO", "SK", "SI", "ES", "SE",
})


def normalise(codes: Iterable[str] | None) -> list[str]:
    """Upper-case, de-duplicate (order kept), and drop member states when EU is present."""
    out: list[str] = []
    for code in codes or ():
        c = str(code or "").strip().upper()
        if c and c not in out:
            out.append(c)
    if EU in out:
        out = [c for c in out if c not in EU_MEMBER_STATES]
    return out


def expand(codes: Iterable[str] | None) -> set[str]:
    """The codes a filter should match: EU stands for each of its member states."""
    out = {str(c).upper() for c in codes or ()}
    if EU in out:
        out |= EU_MEMBER_STATES
    return out


__all__ = ["EU", "EU_MEMBER_STATES", "normalise", "expand"]
