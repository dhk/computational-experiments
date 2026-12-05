"""National Drug Code normalisation (design note, section 5).

Three formats are in use: FDA's 10-digit code in three hyphenated segments
(4-4-2, 5-3-2 or 5-4-1), the 11-digit 5-4-2 billing format, and FDA's 12-digit
6-4-2 format from 7 March 2033. ``ndc11`` is derived only from a hyphenated
code, by left-padding each segment, because an unhyphenated 10-digit string is
ambiguous. An unhyphenated 11-digit string is unambiguous (5-4-2 is fixed
width), so one that lost its leading zeros in a spreadsheet can be restored by
left-padding the whole string; callers record that as a repair.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

PACKAGE_LAYOUTS = {(4, 4, 2): "4-4-2", (5, 3, 2): "5-3-2", (5, 4, 1): "5-4-1", (5, 4, 2): "5-4-2",
                   (6, 4, 2): "6-4-2"}
PRODUCT_LAYOUTS = {(4, 4): "4-4", (5, 3): "5-3", (5, 4): "5-4", (6, 4): "6-4"}
_DIGITS = re.compile(r"\d+")


@dataclass(frozen=True)
class PackageNDC:
    as_delivered: str
    layout: str
    ndc11: str | None  # None for a 6-digit labeler, which has no 11-digit form
    ndc12: str
    product11: str | None
    labeler_code: str  # padded to 5 digits (6 for a 6-digit labeler)
    repaired: bool = False


class NDCError(ValueError):
    """Raised with a short reason code that silver writes to ``rejects``."""

    def __init__(self, reason: str, value: str | None):
        super().__init__(f"{reason}: {value!r}")
        self.reason = reason
        self.value = value


def _segments(value: str, layouts: dict) -> tuple[str, ...]:
    parts = tuple(p.strip() for p in value.strip().split("-"))
    if not all(p and p.isdigit() for p in parts):
        raise NDCError("ndc_not_numeric", value)
    if tuple(len(p) for p in parts) not in layouts:
        raise NDCError("ndc_bad_layout", value)
    return parts


def package(value: str | None) -> PackageNDC:
    """Normalise a package NDC in any of the delivered formats."""
    if value is None or not value.strip():
        raise NDCError("ndc_missing", value)
    raw = value.strip()
    if "-" in raw:
        lab, prod, pkg = _segments(raw, PACKAGE_LAYOUTS)
        layout = PACKAGE_LAYOUTS[(len(lab), len(prod), len(pkg))]
        repaired = False
    else:
        if not raw.isdigit():
            raise NDCError("ndc_not_numeric", value)
        if len(raw) == 10:
            raise NDCError("ndc_ambiguous_10_digit", value)
        if len(raw) > 11:
            raise NDCError("ndc_bad_layout", value)
        repaired = len(raw) < 11
        digits = raw.zfill(11)
        lab, prod, pkg = digits[:5], digits[5:9], digits[9:]
        layout = "5-4-2"
    six = len(lab) == 6
    lab5 = lab if six else lab.zfill(5)
    ndc11 = None if six else lab5 + prod.zfill(4) + pkg.zfill(2)
    return PackageNDC(
        as_delivered=raw,
        layout=layout,
        ndc11=ndc11,
        ndc12=lab.zfill(6) + prod.zfill(4) + pkg.zfill(2),
        product11=None if six else lab5 + prod.zfill(4),
        labeler_code=lab5,
        repaired=repaired,
    )


def product(value: str | None) -> str:
    """Normalise a hyphenated product NDC (labeler-product) to the 9-digit 5-4 ``ndc_product11``."""
    if value is None or not value.strip():
        raise NDCError("ndc_missing", value)
    if "-" not in value:
        raise NDCError("ndc_product_unhyphenated", value)
    lab, prod = _segments(value, PRODUCT_LAYOUTS)
    if len(lab) == 6:
        raise NDCError("ndc_six_digit_labeler", value)
    return lab.zfill(5) + prod.zfill(4)


def from_segments(labeler: str | None, product_code: str | None, package_code: str | None) -> PackageNDC:
    """Build an NDC from separate labeler, product and package codes (SDUD, MDRP).

    The segments may have lost their leading zeros, which padding restores
    because each segment's width is fixed in the 11-digit format.
    """
    parts = [(p or "").strip() for p in (labeler, product_code, package_code)]
    if not all(p.isdigit() for p in parts):
        raise NDCError("ndc_not_numeric", "-".join(parts))
    if len(parts[0]) > 5 or len(parts[1]) > 4 or len(parts[2]) > 2:
        raise NDCError("ndc_bad_layout", "-".join(parts))
    n = package(parts[0].zfill(5) + "-" + parts[1].zfill(4) + "-" + parts[2].zfill(2))
    return PackageNDC(as_delivered="-".join(parts), layout="5-4-2", ndc11=n.ndc11, ndc12=n.ndc12,
                      product11=n.product11, labeler_code=n.labeler_code, repaired=False)


def hyphenate11(ndc11: str) -> str:
    return f"{ndc11[:5]}-{ndc11[5:9]}-{ndc11[9:]}"
