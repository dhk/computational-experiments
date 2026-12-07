"""Which owner and licensee names are published, and which are withheld.

DHK's rules:

* 2026-12-05: withhold the name where the entity type (ASR) or applicant type (ULS)
  is Individual or not given, since such a filer may be a person.
* 2026-12-06: publish it anyway where the same filer also files under a business
  type, or (ASR only) holds at least ``PUBLISH_MIN_STRUCTURES`` current structures
  under an Individual or missing type. Every other ULS Individual or missing name
  stays withheld. The attention line of the mailing address is published only on
  rows whose name is published.

"Same filer" means the same FRN where one is filed, otherwise the same normalized
name (upper case, letters and digits only). The key is built from bronze, where the
person-name parts still exist; silver keeps only the result, ``name_withheld``.
"""
from __future__ import annotations

from . import contact

PUBLISH_MIN_STRUCTURES = 10
INDIVIDUAL = "I"
PERSON_PARTS = ("first_name", "mi", "last_name", "suffix")

# Why a withheld-by-type filer is published anyway.
REASON_BUSINESS_TYPE = "files_as_business"
REASON_HOLDINGS = "holds_min_structures"


def blank(expr: str) -> str:
    return f"nullif(trim(cast({expr} as varchar)), '')"


def type_withheld(col: str) -> str:
    """True where the filed type is Individual or not given."""
    return f"({blank(col)} is null or upper(trim(cast({col} as varchar))) = '{INDIVIDUAL}')"


def norm(expr: str) -> str:
    """Upper case, letters and digits only, single spaces; '' for nothing."""
    return f"trim(regexp_replace(upper(coalesce(cast({expr} as varchar), '')), '[^A-Z0-9]+', ' ', 'g'))"


def filer_name(alias: str, entity_name: str = "entity_name") -> str:
    """The filed name: the entity name, else the person-name parts joined."""
    parts = ", ".join(blank(f"{alias}.{p}") for p in PERSON_PARTS)
    return f"coalesce({blank(f'{alias}.{entity_name}')}, nullif(concat_ws(' ', {parts}), ''))"


def filer_key(alias: str, fallback: str) -> str:
    """FRN where filed, else the normalized name, else ``fallback`` (unique per row)."""
    name = norm(filer_name(alias))
    return (f"case when {blank(f'{alias}.frn')} is not null then 'F:' || trim(cast({alias}.frn as varchar)) "
            f"when {name} <> '' then 'N:' || {name} "
            f"else 'U:' || cast({fallback} as varchar) end")


def withheld(type_col: str, key_col: str, name_col: str, published: str = "published_filer_keys") -> str:
    """True where the name is withheld: type Individual or not given and not a published
    filer, or a name that holds an email address, a phone number or a PO box (#64), whoever
    filed it. Never null."""
    return (f"(({type_withheld(type_col)} and {key_col} not in (select filer_key from {published})) "
            f"or coalesce({contact.holds_contact(name_col)}, false))")


def empty_published(con) -> None:
    con.sql("create or replace temp table published_filer_keys (filer_key varchar, reason varchar)")
