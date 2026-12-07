"""Contact-shaped text in published name columns (#64).

Some filers paste a mailing address, a phone number or an email into the owner or
licensee name. A published name that contains an email address, a phone number or a
PO box is withheld, the same way as a name whose filer may be a person (silver
``owner_name_withheld`` and ``uls.silver.licensee_name_withheld``). Names that only look
like a street address are kept: most are business names such as "1200 Sixth Street
L.L.C.". Decided by DHK on 2026-12-07.

The patterns are RE2 (DuckDB's regexp engine) and are shared with
``checks/contact_scan.py``, so a rescan after a rebuild counts 0 for these three in
any name the pipeline publishes.
"""
from __future__ import annotations

EMAIL = r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"
# A North American number with separators, or a phone word followed by digits.
# Bare 10-digit runs are left out on purpose: FRNs and file numbers are 10 digits.
PHONE = (r"(\(\s*[2-9]\d{2}\s*\)\s*|\b[2-9]\d{2}[\s.-])[2-9]\d{2}[\s.-]\d{4}\b"
         r"|(?i:\b(tel|phone|ph|fax|cell|mobile)\b)[\s:.#]*\+?\d")
PO_BOX = r"(?i)\bp\.?\s*o\.?\s*box\b|\bpost\s+office\s+box\b"

# The patterns that withhold a published name.
NAME_WITHHELD_PATTERNS = {"email": EMAIL, "phone": PHONE, "po_box": PO_BOX}


def _literal(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def holds_contact(col: str) -> str:
    """SQL that is true where ``col`` contains an email address, a phone number or a PO box.

    Null for a null ``col``, so it combines with ``or`` like the type rules do.
    """
    return "(" + " or ".join(f"regexp_matches({col}, {_literal(p)})"
                             for p in NAME_WITHHELD_PATTERNS.values()) + ")"
