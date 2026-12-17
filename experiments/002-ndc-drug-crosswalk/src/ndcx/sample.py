"""A small, made-up sample of every source, in two weekly snapshots.

Every name, code and price here is invented. The layouts follow ``sources.py``
and deliberately include the awkward cases the pipeline must handle: all three
10-digit NDC layouts, an ambiguous unhyphenated NDC, an NDC that lost its
leading zeros, title lines above a CMS header, a CPT-shaped code, an NSDE row
whose NDC11 disagrees with its item code, suppressed Medicaid cells, an
unexpected column, and CMS files present in one snapshot and absent the next.

Between the snapshots: a labeler is renamed, a package leaves the Directory
(NSDE still knows it), a package is added, an excluded product is relisted, a
class is added, and RxNorm remaps one NDC.
"""

from __future__ import annotations

import csv
import io
import zipfile
from datetime import date
from pathlib import Path

from .acquire import register_local
from .sources import FDA_PACKAGE, FDA_PRODUCT

SNAPSHOTS = (date(2026, 11, 22), date(2026, 11, 29))


def _tsv(header, rows) -> str:
    return "".join("\t".join(r) + "\r\n" for r in [header, *rows])


def _csv(header, rows, preamble=()) -> str:
    buf = io.StringIO()
    for line in preamble:
        buf.write(line + "\r\n")
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(header)
    w.writerows(rows)
    return buf.getvalue()


def _product(productndc, typ, name, nonprop, form, route, start, cat, appno, labeler, subs, strengths, units,
             classes, dea="", flag="N", end=""):
    pid = productndc + "_00000000-0000-4000-8000-" + productndc.replace("-", "").zfill(12)
    return [pid, productndc, typ, name, "", nonprop, form, route, start, end, cat, appno, labeler, subs,
            strengths, units, classes, dea, flag, "20271231"]


def products(snap: date) -> tuple[list[list[str]], list[list[str]]]:
    second = snap == SNAPSHOTS[1]
    listed = [
        _product("0999-0101", "HUMAN PRESCRIPTION DRUG", "Examplol", "EXAMPLOL HYDROCHLORIDE", "TABLET", "ORAL",
                 "20200115", "ANDA", "ANDA299001",
                 "SYNTHETIC PHARMA HOLDINGS INC" if second else "SYNTHETIC PHARMA INC",
                 "EXAMPLOL HYDROCHLORIDE", "10", "mg/1",
                 "Example Blocker [EPC], Example Receptor Antagonists [MoA]"),
        _product("12345-678", "HUMAN PRESCRIPTION DRUG", "Madeupadol", "ALPHAMADE AND BETAMADE", "TABLET", "ORAL",
                 "20190301", "NDA", "NDA299002", "MADEUP LABS LLC", "ALPHAMADE; BETAMADE", "325; 5",
                 "mg/1; mg/1", "Madeup Analgesic [EPC]", dea="CII"),
        _product("54321-0012", "HUMAN PRESCRIPTION DRUG", "Fictimab", "FICTIMAB", "INJECTION, SOLUTION",
                 "INTRAVENOUS; SUBCUTANEOUS", "20230601", "BLA", "BLA299003", "FICTION BIO INC", "FICTIMAB",
                 "100", "mg/mL",
                 "Fiction Inhibitor [EPC], Fiction Modulators [MoA]" if second else "Fiction Inhibitor [EPC]"),
        # A product row whose marketing start date does not parse: kept, date rejected.
        _product("54321-0013", "HUMAN OTC DRUG", "Testcream", "TESTOLINE", "CREAM", "TOPICAL", "2026-99-99",
                 "OTC MONOGRAPH DRUG", "M999", "FICTION BIO INC", "TESTOLINE", "1", "g/100g", ""),
    ]
    relisted = _product("54321-0099", "HUMAN PRESCRIPTION DRUG", "Laterol", "LATEROL", "CAPSULE", "ORAL",
                        "20240101", "NDA", "NDA299004", "FICTION BIO INC", "LATEROL", "50", "mg/1",
                        "Example Blocker [EPC]")
    excluded = []
    if second:
        listed.append(relisted)
    else:
        relisted[18] = "E"
        excluded.append(relisted)
    return listed, excluded


def packages(snap: date) -> tuple[list[list[str]], list[list[str]]]:
    second = snap == SNAPSHOTS[1]

    def pkg(productndc, code, desc, start, flag="N", sample="N", end=""):
        pid = productndc + "_00000000-0000-4000-8000-" + productndc.replace("-", "").zfill(12)
        return [pid, productndc, code, desc, start, end, flag, sample]

    listed = [
        pkg("0999-0101", "0999-0101-30", "30 TABLET in 1 BOTTLE (0999-0101-30)", "20200115"),
        pkg("12345-678", "12345-678-01", "100 TABLET in 1 BOTTLE (12345-678-01)", "20190301"),
        pkg("54321-0012", "54321-0012-1", "1 VIAL in 1 CARTON (54321-0012-1) > 1 mL in 1 VIAL", "20230601"),
        pkg("54321-0013", "54321-0013-10", "1 TUBE in 1 CARTON (54321-0013-10)", "20250101", sample="Y"),
        # Unhyphenated 10 digits: ambiguous, rejected.
        pkg("12345-678", "1234567802", "BAD CODE", "20190301"),
    ]
    if not second:
        listed.append(pkg("0999-0101", "0999-0101-90", "90 TABLET in 1 BOTTLE (0999-0101-90)", "20200115"))
    else:
        listed.append(pkg("12345-678", "12345-678-05", "500 TABLET in 1 BOTTLE (12345-678-05)", "20261120"))
    relisted = pkg("54321-0099", "54321-0099-01", "30 CAPSULE in 1 BOTTLE (54321-0099-01)", "20240101")
    excluded = []
    if second:
        listed.append(relisted)
    else:
        relisted[6] = "E"
        excluded.append(relisted)
    return listed, excluded


def ndc_zip(snap: date) -> dict[str, str]:
    listed, _ = products(snap)
    pk, _ = packages(snap)
    header = [c.upper() for c in FDA_PACKAGE]
    if snap == SNAPSHOTS[0]:  # an unexpected column, kept in _extra_fields
        header = header + ["FUTURE_FIELD"]
        pk = [r + (["future value"] if i == 0 else [""]) for i, r in enumerate(pk)]
    return {"product.txt": _tsv([c.upper() for c in FDA_PRODUCT], listed), "package.txt": _tsv(header, pk)}


def excluded_zip(snap: date) -> dict[str, str]:
    _, ex = products(snap)
    _, exp = packages(snap)
    return {"Products_excluded.txt": _tsv([c.upper() for c in FDA_PRODUCT], ex),
            "Packages_excluded.txt": _tsv([c.upper() for c in FDA_PACKAGE], exp)}


def nsde() -> str:
    header = ["Item Code", "NDC11", "Proprietary Name", "Product Type", "Marketing Category",
              "Application Number or Monograph ID", "Dosage Form", "Marketing Start Date", "Marketing End Date",
              "Billing Unit", "Inactivation Date", "Reactivation Date"]
    rows = [
        ["0999-0101-30", "00999010130", "Examplol", "HUMAN PRESCRIPTION DRUG", "ANDA", "ANDA299001", "TABLET",
         "20200115", "", "EA", "", ""],
        ["0999-0101-90", "00999010190", "Examplol", "HUMAN PRESCRIPTION DRUG", "ANDA", "ANDA299001", "TABLET",
         "20200115", "20261125", "EA", "", ""],
        ["12345-678-01", "12345067801", "Madeupadol", "HUMAN PRESCRIPTION DRUG", "NDA", "NDA299002", "TABLET",
         "20190301", "", "EA", "", ""],
        ["54321-0012-1", "54321001201", "Fictimab", "HUMAN PRESCRIPTION DRUG", "BLA", "BLA299003",
         "INJECTION, SOLUTION", "20230601", "", "ML", "", ""],
        # Known only to NSDE: inactivated, absent from the Directory.
        ["0999-0200-10", "00999020010", "Oldexamplol", "HUMAN PRESCRIPTION DRUG", "ANDA", "ANDA299005",
         "TABLET", "20100101", "20250630", "EA", "20250630", ""],
        # NDC11 disagrees with the item code: rejected.
        ["12345-678-09", "12345067808", "Madeupadol", "HUMAN PRESCRIPTION DRUG", "NDA", "NDA299002", "TABLET",
         "20190301", "", "EA", "", ""],
    ]
    return _csv(header, rows)


def rxnorm(snap: date) -> dict[str, str]:
    second = snap == SNAPSHOTS[1]

    def conso(rxcui, rxaui, tty, s, sab="RXNORM"):
        return [rxcui, "ENG", "", "", "", "", "", rxaui, "", "", "", sab, tty, rxcui, s, "", "N", "4096"]

    def sat(rxcui, atv, atn="NDC", sab="RXNORM"):
        return [rxcui, "", "", "", "CUI", "", "", "", atn, sab, atv, "N", "4096"]

    def rel(c1, rela, c2):
        return [c1, "", "CUI", "RO", c2, "", "CUI", rela, "", "", "RXNORM", "", "", "", "N", "4096"]

    concepts = [conso("900001", "8000001", "SY", "examplol 10mg tab"),
                conso("900001", "8000002", "SCD", "Examplol Hydrochloride 10 MG Oral Tablet"),
                conso("900002", "8000003", "SCD", "Alphamade 325 MG / Betamade 5 MG Oral Tablet"),
                conso("900003", "8000004", "SBD", "Alphamade 325 MG / Betamade 5 MG Oral Tablet [Madeupadol]"
                      + (" Extended" if second else "")),  # RxNorm renames a concept
                conso("900010", "8000005", "IN", "Examplol"),
                # Ingredients of the Alphamade/Betamade tablet, through its clinical drug components.
                conso("900020", "8000007", "IN", "Alphamade"),
                conso("900021", "8000008", "IN", "Betamade"),
                conso("900022", "8000009", "SCDC", "Alphamade 325 MG"),
                conso("900023", "8000010", "SCDC", "Betamade 5 MG"),
                # Another drug sharing the Alphamade component: a walk that climbs would reach Gammamade.
                conso("900024", "8000011", "SCD", "Alphamade 325 MG / Gammamade 10 MG Oral Tablet"),
                conso("900025", "8000012", "SCDC", "Gammamade 10 MG"),
                conso("900026", "8000013", "IN", "Gammamade"),
                # A source-asserted name and NDC (FDA SPL): only RxNorm's own rows are used.
                conso("900001", "8000006", "DP", "SPL-ONLY NAME", sab="MTHSPL")]
    ndcs = [sat("900001", "00999010130"), sat("900001", "00999010190"),
            sat("900003" if second else "900002", "12345067801"),
            sat("900002", "1234"),  # not 11 digits: rejected
            sat("900001", "88888888888", sab="MTHSPL")]  # source-asserted NDC: not used
    if second:
        ndcs.append(sat("900002", "12345067805"))
    rels = [rel("900010", "ingredient_of", "900001"), rel("900001", "has_ingredient", "900010"),
            rel("900002", "tradename_of", "900003"),
            rel("900002", "consists_of", "900022"), rel("900023", "constitutes", "900002"),
            rel("900022", "has_ingredient", "900020"), rel("900021", "ingredient_of", "900023"),
            rel("900024", "consists_of", "900022"), rel("900024", "consists_of", "900025"),
            rel("900025", "has_ingredient", "900026")]
    rrf = lambda rows: "".join("|".join(r) + "|\n" for r in rows)  # noqa: E731
    return {"rrf/RXNCONSO.RRF": rrf(concepts), "rrf/RXNSAT.RRF": rrf(ndcs), "rrf/RXNREL.RRF": rrf(rels)}


MEDRT_VERSIONS = {SNAPSHOTS[0]: "2026.11.02", SNAPSHOTS[1]: "2026.12.07"}
MESH_SAMPLE_YEAR = 2027


def medrt(snap: date) -> dict[str, str]:
    """A made-up MED-RT Core XML release: associations, one concept, a qualifier and edge cases."""
    second = snap == SNAPSHOTS[1]

    def assoc(name, from_ns, from_name, from_code, to_ns, to_name, to_code, qualifier=""):
        return (f"  <association>\n    <namespace>MEDRT</namespace>\n    <name>{name}</name>\n"
                f"    <from_namespace>{from_ns}</from_namespace>\n    <from_name>{from_name}</from_name>\n"
                f"    <from_code>{from_code}</from_code>\n    <to_namespace>{to_ns}</to_namespace>\n"
                f"    <to_name>{to_name}</to_name>\n    <to_code>{to_code}</to_code>\n{qualifier}"
                f"  </association>\n")

    qualifier = ("    <qualifier>\n      <namespace>MEDRT</namespace>\n      <name>source</name>\n"
                 "      <value>made-up</value>\n    </qualifier>\n")
    rows = [
        assoc("may_treat", "RxNorm", "Examplol", "900010", "MeSH", "Hypertension", "M0900001"),
        # MED-RT renames the condition in the second release: a new version of the link.
        assoc("may_treat", "RxNorm", "Alphamade", "900020", "MeSH", "Pain, Acute" if second else "Pain",
              "M0900002"),
        assoc("may_treat", "RxNorm", "Alphamade", "900020", "MeSH", "Pain", "M0900002", qualifier),  # repeat
        assoc("CI_with", "RxNorm", "Alphamade", "900020", "MeSH", "Liver Diseases", "M0900005"),  # not published
        assoc("may_treat", "RxNorm", "Betamade", "900021", "SNOMED CT", "Made-up finding", "38341003"),
        assoc("may_treat", "RxNorm", "Alphamade", "900020", "MeSH", "Bad code", "X12345"),  # rejected
        assoc("may_treat", "RxNorm", "Gammamade", "900026", "MeSH", "Diabetes Mellitus", "M0900004"),
        assoc("has_MoA", "MEDRT", "Made-up Class", "N0000000001", "MEDRT", "Made-up Mechanism", "N0000000002"),
    ]
    if second:  # one link added, one dropped; two links to concepts MeSH maps loosely or not at all
        rows.append(assoc("may_treat", "RxNorm", "Betamade", "900021", "MeSH", "Hypertension", "M0900001"))
        rows.append(assoc("may_treat", "RxNorm", "Gammamade", "900026", "MeSH", "Made-up Syndrome", "M0900006"))
        rows.append(assoc("may_prevent", "RxNorm", "Gammamade", "900026", "MeSH", "Made-up Unlisted", "M0900007"))
    else:
        rows.append(assoc("may_prevent", "RxNorm", "Betamade", "900021", "MeSH", "Stroke", "M0900003"))
    version = MEDRT_VERSIONS[snap]
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n<terminology>\n  <namespace>MEDRT</namespace>\n'
           f"  <version>{version}</version>\n"
           "  <concept>\n    <namespace>MEDRT</namespace>\n    <name>Made-up Class</name>\n"
           "    <code>N0000000001</code>\n  </concept>\n"
           + "".join(rows) + "</terminology>\n")
    return {f"Core_MEDRT_{version}_XML.xml": xml}


def nadac(snap: date) -> str:
    header = ["NDC Description", "NDC", "NADAC_Per_Unit", "Effective_Date", "Pricing_Unit",
              "Pharmacy_Type_Indicator", "OTC", "Explanation_Code", "Classification_for_Rate_Setting",
              "Corresponding_Generic_Drug_NADAC_Per_Unit", "Corresponding_Generic_Drug_Effective_Date",
              "As of Date"]
    as_of = "11/19/2026" if snap == SNAPSHOTS[0] else "11/26/2026"
    rows = [
        ["EXAMPLOL HCL 10 MG TABLET", "00999010130", "0.12345", "11/19/2026", "EA", "C/I", "N", "1", "G", "", "", as_of],
        ["MADEUPADOL 325-5 MG TABLET", "12345067801", "0.50000", "10/01/2026", "EA", "C/I", "N", "4", "B",
         "0.20000", "10/01/2026", as_of],
        # Lost its leading zeros in a spreadsheet: restored by padding.
        ["EXAMPLOL HCL 10 MG TABLET", "999010190", "0.10000", "11/19/2026", "EA", "C/I", "N", "1", "G", "", "", as_of],
        ["NOT AN NDC", "ABC", "1.00000", "11/19/2026", "EA", "C/I", "N", "", "G", "", "", as_of],
    ]
    if snap == SNAPSHOTS[1]:
        rows.append(["EXAMPLOL HCL 10 MG TABLET", "00999010130", "0.11000", "11/26/2026", "EA", "C/I", "N", "1",
                     "G", "", "", as_of])
    return _csv(header, rows)


def asp_payment_limit() -> str:
    # Laid out like CMS's section 508 CSV: title and note lines, rows of bare commas, and two
    # trailing columns with no header.
    preamble = ["Payment Allowance Limits for Medicare Part B Drugs (made-up sample),,,,,,,,,,,,", ",,,,,,,,,,,,",
                '"Effective October 1, 2026 through December 31, 2026",,,,,,,,,,,,', ",,,,,,,,,,,,",
                "Note 1: Made up.,,,,,,,,,,,,", ",,,,,,,,,,,,"]
    header = ["HCPCS Code", "Short Description", "HCPCS Code Dosage", "Payment Limit", "Co-insurance Percentage",
              "Vaccine AWP%", "Vaccine Limit", "Blood AWP%", "Blood limit", "Clotting Factor", "Notes", "", ""]
    rows = [["J9990", "Fictimab injection", "10 MG", "12.345", "20.000", "", "", "", "", "", "", "", ""],
            ["Q9990", "Examplol oral", "1 MG", "0.250", "20.000", "", "", "", "", "", "", "", ""],
            ["90999", "A CPT-coded line", "1 ML", "99.000", "20.000", "", "", "", "", "", "", "", ""],  # withheld
            [""] * 13]
    return _csv(header, rows, preamble)


def asp_ndc_hcpcs() -> str:
    preamble = ["October 2026 ASP NDC - HCPCS Crosswalk (made-up sample),,,,,,,,,", ",,,,,,,,,"]
    header = ["_2026_CODE", "Short Description", "LABELER NAME", "Drug Name", "NDC2", "HCPCS dosage",
              "PKG SIZE", "PKG QTY", "BILLUNITS", "BILLUNITSPKG"]
    rows = [["J9990", "Fictimab injection", "FICTION BIO INC", "FICTIMAB", "54321-0012-01", "10 MG", "1", "1",
             "10", "10"],
            ["90999", "A CPT-coded line", "FICTION BIO INC", "FICTIMAB", "54321-0012-01", "1 ML", "1", "1",
             "1", "1"]]
    return _csv(header, rows, preamble)


def mdrp_product() -> str:
    header = ["Year", "Quarter", "Labeler Name", "NDC", "Labeler Code", "Product Code", "Package Size Code",
              "Drug Category", "Drug Type Indicator", "Termination Date", "Unit Type", "Units Per Pkg Size",
              "FDA Approval Date", "Market Date", "FDA Therapeutic Equivalence Code", "FDA Product Name",
              "Clotting Factor Indicator", "Pediatric Indicator", "Package Size Intro Date",
              "Purchased Product Date", "COD Status", "FDA Application Number", "Reactivation Date",
              "Line Extension Drug Indicator"]
    rows = [["2026", "3", "SYNTHETIC PHARMA INC", "00999010130", "00999", "0101", "30", "N", "1", "", "TAB",
             "30", "01/15/2020", "01/15/2020", "AB", "EXAMPLOL HCL", "N", "N", "01/15/2020", "", "03",
             "ANDA299001", "", "N"],
            ["2026", "2", "SYNTHETIC PHARMA INC", "00999010130", "00999", "0101", "30", "N", "1", "", "TAB",
             "30", "01/15/2020", "01/15/2020", "AB", "EXAMPLOL HCL", "N", "N", "01/15/2020", "", "02",
             "ANDA299001", "", "N"],  # older quarter: superseded
            ["2026", "3", "FICTION BIO INC", "54321001201", "54321", "0012", "01", "S", "2", "", "ML", "1",
             "06/01/2023", "06/01/2023", "", "FICTIMAB", "N", "N", "06/01/2023", "", "07", "BLA299003",
             "03/04/2015 12:00:00 AM", "N"]]  # CMS writes some dates with a time
    return _csv(header, rows)


def sdud() -> str:
    header = ["Utilization Type", "State", "Labeler Code", "Product Code", "Package Size", "Year", "Quarter",
              "Suppression Used", "Product Name", "Units Reimbursed", "Number of Prescriptions",
              "Total Amount Reimbursed", "Medicaid Amount Reimbursed", "Non Medicaid Amount Reimbursed", "NDC",
              "Latitude", "Longitude"]
    rows = [
        # Labeler code lost its leading zeros; the NDC column is blank, so segments are used.
        ["FFSU", "CA", "999", "101", "30", "2025", "4", "false", "EXAMPLOL H", "1200.5", "40", "350.75",
         "300.00", "50.75", "", "36.1", "-119.7"],
        ["FFSU", "TX", "999", "101", "30", "2025", "4", "true", "EXAMPLOL H", "", "", "", "", "",
         "00999010130", "", ""],
        ["MCOU", "XX", "999", "101", "30", "2025", "4", "false", "EXAMPLOL H", "5000", "180", "1500.00",
         "1400.00", "100.00", "00999010130", "", ""],
        ["FFSU", "CA", "999", "101", "30", "2025", "4", "false", "EXAMPLOL H", "1200.5", "40", "350.75",
         "300.00", "50.75", "00999010130", "", ""],  # duplicate key: rejected
    ]
    return _csv(header, rows)


def mesh_desc() -> dict[str, str]:
    """Made-up MeSH descriptor records: two concepts under one descriptor, and the rest one each."""
    def record(ui, name, concepts, cls="1"):
        cs = "".join(f'      <Concept PreferredConceptYN="{"Y" if i == 0 else "N"}">\n'
                     f"        <ConceptUI>{c}</ConceptUI>\n        <ConceptName><String>{n}</String></ConceptName>\n"
                     f"        <TermList><Term><String>{n}</String></Term></TermList>\n      </Concept>\n"
                     for i, (c, n) in enumerate(concepts))
        return (f'  <DescriptorRecord DescriptorClass="{cls}">\n    <DescriptorUI>{ui}</DescriptorUI>\n'
                f"    <DescriptorName><String>{name}</String></DescriptorName>\n"
                f"    <TreeNumberList><TreeNumber>C99.000</TreeNumber></TreeNumberList>\n"
                f"    <ConceptList>\n{cs}    </ConceptList>\n  </DescriptorRecord>\n")
    xml = ('<?xml version="1.0"?>\n<DescriptorRecordSet LanguageCode="eng">\n'
           + record("D900001", "Hypertension", [("M0900001", "Hypertension"), ("M0900011", "Blood Pressure, High")])
           + record("D900002", "Pain", [("M0900002", "Pain")])
           + record("D900003", "Stroke", [("M0900003", "Stroke"), ("M000900013", "Brain Infarction")])  # 9-digit ID
           + record("D900004", "Diabetes Mellitus", [("M0900014", "Diabetes Mellitus")])
           + record("D900005", "Rare Diseases", [("M0900015", "Rare Diseases"), ("M09X", "Bad Concept")])  # rejected
           + record("D900006", "Made-up Organ Diseases", [("M0900016", "Made-up Organ Diseases")])
           + record("D9X", "Bad Descriptor", [("M0900099", "Bad Descriptor")])  # rejected
           + "</DescriptorRecordSet>\n")
    return {f"desc{MESH_SAMPLE_YEAR}.xml": xml}


def mesh_supp() -> dict[str, str]:
    """Made-up supplementary concept records: one major heading among two, and two without one."""
    def record(ui, name, concept, headings, cls="3"):
        hs = "".join(f"      <HeadingMappedTo>\n        <DescriptorReferredTo>\n          <DescriptorUI>{d}</DescriptorUI>\n"
                     f"          <DescriptorName><String>{n}</String></DescriptorName>\n        </DescriptorReferredTo>\n"
                     + (f"        <QualifierReferredTo><QualifierUI>{q}</QualifierUI>"
                        f"<QualifierName><String>made-up</String></QualifierName></QualifierReferredTo>\n" if q else "")
                     + "      </HeadingMappedTo>\n" for d, n, q in headings)
        return (f'  <SupplementalRecord SCRClass="{cls}">\n    <SupplementalRecordUI>{ui}</SupplementalRecordUI>\n'
                f"    <SupplementalRecordName><String>{name}</String></SupplementalRecordName>\n"
                f"    <HeadingMappedToList>\n{hs}    </HeadingMappedToList>\n"
                f'    <ConceptList>\n      <Concept PreferredConceptYN="Y">\n        <ConceptUI>{concept}</ConceptUI>\n'
                f"        <ConceptName><String>{name}</String></ConceptName>\n      </Concept>\n    </ConceptList>\n"
                f"  </SupplementalRecord>\n")
    xml = ('<?xml version="1.0"?>\n<SupplementalRecordSet LanguageCode="eng">\n'
           # MED-RT's "Diabetes Mellitus" here is a made-up rare form: two headings, one major.
           + record("C900001", "Made-up Rare Diabetes", "M0900004",
                    [("*D900004", "Diabetes Mellitus", ""), ("D900005", "Rare Diseases", ""),
                     ("*D900004", "Diabetes Mellitus", "Q000000")])  # the same heading with a qualifier
           + record("C900002", "Made-up Syndrome", "M0900006",
                    [("D900005", "Rare Diseases", ""), ("D900006", "Made-up Organ Diseases", "")])
           + "</SupplementalRecordSet>\n")
    return {f"supp{MESH_SAMPLE_YEAR}.xml": xml}


DOID_VERSIONS = {SNAPSHOTS[0]: "2026-11-01", SNAPSHOTS[1]: "2026-11-29"}


def doid(snap: date) -> str:
    """A made-up Human Disease Ontology OBO file: exact, range and ancestor links, an obsolete term, bad codes."""
    second = snap == SNAPSHOTS[1]
    pain_code = "xref: ICD10CM:G89.29\n" if second else ""  # the second release codes pain itself
    return (f"format-version: 1.2\ndata-version: releases/{DOID_VERSIONS[snap]}/doid.obo\n"
            "ontology: doid\n\n"
            "[Term]\nid: DOID:9000\nname: made-up cardiovascular disease\nxref: ICD10CM:I00-I99\n\n"
            "[Term]\nid: DOID:9001\nname: hypertension\ndef: \"A made-up definition! {not a qualifier}\" []\n"
            "xref: ICD10CM:I10\nxref: MESH:D900001\nis_a: DOID:9000 ! made-up cardiovascular disease\n\n"
            f"[Term]\nid: DOID:9002\nname: pain\n{pain_code}xref: MESH:D900002\n"
            "is_a: DOID:9003 ! made-up symptom\n\n"
            "[Term]\nid: DOID:9003\nname: made-up symptom\nxref: ICD10CM:R52\n\n"
            "[Term]\nid: DOID:9004\nname: stroke\nxref: ICD10CM:I63.9\nxref: MESH:D900003\n\n"
            "[Term]\nid: DOID:9005\nname: diabetes mellitus\nxref: ICD10CM:E11\nxref: ICD10CM:E11.9.9\n"
            "xref: ICD10CM:Z99.99\nxref: MESH:D900004\n\n"
            "[Term]\nid: DOID:9006\nname: obsolete made-up disease\nis_obsolete: true\n"
            "xref: ICD10CM:E88.9\nxref: MESH:D900006\n\n"
            "[Typedef]\nid: has_symptom\nname: has_symptom\nxref: RO:0002452\n")


def mondo() -> str:
    """A made-up Mondo OBO file: equivalence marks in the qualifier blocks, a range and a broad match."""
    eq = '{source="MONDO:equivalentTo"}'
    return ("format-version: 1.2\ndata-version: releases/2026-11-15/mondo.owl\nontology: mondo\n\n"
            f"[Term]\nid: MONDO:0000001\nname: hypertensive disorder\nxref: ICD10CM:I10 {eq}\n"
            f"xref: MESH:D900001 {eq}\n"
            'xref: ICD10CM:I63.9 {source="MONDO:obsoleteEquivalent"}\n\n'  # never mapped
            f"[Term]\nid: MONDO:0000002\nname: diabetes mellitus\nxref: ICD10CM:E08-E13 "
            '{source="MONDO:relatedTo"}\n'
            f"xref: ICD10CM:E11.9 {eq}\nxref: MESH:D900004 {eq}\n\n"
            "[Term]\nid: MONDO:0000003\nname: made-up syndrome\n"
            'xref: ICD10CM:E88.9 {source="ORCID:0000-0000-0000-0000", source="DOID:9006"}\n'
            f"xref: MESH:C900002 {eq}\n\n"
            f"[Term]\nid: MONDO:0000004\nname: stroke disorder\nxref: ICD10CM:I63.9 {eq}\n"
            'xref: MESH:D900003 {source="MONDO:obsoleteEquivalent"}\n\n'
            f"[Term]\nid: MONDO:0000005\nname: pain disorder\nxref: ICD10CM:G89 "
            '{source="MONDO:broadMatch"}\n'
            f"xref: ICD10CM:G89.29 {eq}\nxref: MESH:D900002 {eq}\nis_a: MONDO:0000006 {{source=\"made-up\"}}\n\n"
            "[Term]\nid: MONDO:0000006\nname: made-up disease or disorder\n\n")


ICD10CM_YEARS = {SNAPSHOTS[0]: 2026, SNAPSHOTS[1]: 2027}


def icd10cm_order(snap: date) -> dict[str, str]:
    """A made-up slice of the NCHS order file, fixed width, with a bad code and a bad flag."""
    second = snap == SNAPSHOTS[1]
    codes = [("E11", "0", "Type 2 diabetes mellitus", "Type 2 diabetes mellitus"),
             ("E119", "1", "Type 2 diabetes mellitus without complications",
              "Type 2 diabetes mellitus without complications"),
             ("E1165", "1", "Type 2 diabetes mellitus with hyperglycemia", "Type 2 diabetes mellitus with hyperglycemia"),
             ("E116", "0", "Type 2 diabetes mellitus w oth complications",
              "Type 2 diabetes mellitus with other specified complications"),
             ("E88", "0", "Other and unsp metabolic disorders", "Other and unspecified metabolic disorders"),
             ("E889", "1", "Metabolic disorder, unspecified", "Metabolic disorder, unspecified"),
             ("G89", "0", "Pain, not elsewhere classified", "Pain, not elsewhere classified"),
             ("G892", "0", "Chronic pain, not elsewhere classified", "Chronic pain, not elsewhere classified"),
             ("G8929", "1", "Other chronic pain", "Other chronic pain"),
             ("I10", "1", "Essential (primary) hypertension", "Essential (primary) hypertension"),
             ("I63", "0", "Cerebral infarction", "Cerebral infarction"),
             ("I639", "1", "Cerebral infarction, unspecified", "Cerebral infarction, unspecified"),
             ("R52", "1", "Pain, unspecified", "Pain, unspecified"),
             ("E1!", "1", "Bad code", "Bad code"),  # rejected: icd10cm_code_malformed
             ("E118", "X", "Bad flag", "Bad flag")]  # rejected: icd10cm_flag_malformed
    if second:  # the next fiscal year adds a code
        codes.insert(3, ("E11A", "1", "Type 2 diabetes mellitus without complications in remission",
                         "Type 2 diabetes mellitus without complications in remission"))
    lines = [f"{i:05d} {c:<7} {flag} {short:<60} {long_}" for i, (c, flag, short, long_) in enumerate(codes, 1)]
    year = ICD10CM_YEARS[snap]
    return {f"Code Descriptions/icd10cm-order-{year}.txt": "\n".join(lines) + "\n"}


def icd10cm_tabular(snap: date) -> dict[str, str]:
    """A made-up slice of the NCHS tabular list: chapters, sections (blocks) and categories."""
    def chapter(num, desc, sections):
        body = "".join(f'  <section id="{sid}">\n   <desc>{sdesc}</desc>\n'
                       + "".join(f"   <diag>\n    <name>{c}</name>\n    <desc>{t}</desc>\n"
                                 f"    <diag><name>{c}.9</name><desc>{t}, unspecified</desc></diag>\n   </diag>\n"
                                 for c, t in cats)
                       + "  </section>\n" for sid, sdesc, cats in sections)
        return f" <chapter>\n  <name>{num}</name>\n  <desc>{desc}</desc>\n{body} </chapter>\n"
    year = ICD10CM_YEARS[snap]
    xml = ('<?xml version="1.0" encoding="utf-8"?>\n<ICD10CM.tabular>\n'
           f" <version>{year}</version>\n"
           + chapter("4", "Endocrine, nutritional and metabolic diseases (E00-E89)",
                     [("E08-E13", "Diabetes mellitus (E08-E13)", [("E11", "Type 2 diabetes mellitus")]),
                      ("E70-E88", "Metabolic disorders (E70-E88)", [("E88", "Other and unspecified metabolic disorders")])])
           + chapter("6", "Diseases of the nervous system (G00-G99)",
                     [("G89-G99", "Other disorders of the nervous system (G89-G99)",
                       [("G89", "Pain, not elsewhere classified")])])
           + chapter("9", "Diseases of the circulatory system (I00-I99)",
                     [("I10-I1A", "Hypertensive diseases (I10-I1A)", [("I10", "Essential (primary) hypertension")]),
                      ("I60-I69", "Cerebrovascular diseases (I60-I69)", [("I63", "Cerebral infarction")])])
           + chapter("18", "Symptoms, signs and abnormal clinical and laboratory findings, not elsewhere "
                           "classified (R00-R99)",
                     [("R50-R69", "General symptoms and signs (R50-R69)", [("R52", "Pain, unspecified")])])
           + "</ICD10CM.tabular>\n")
    return {f"icd10cm-table-and-index-{year}/icd10cm-tabular_-{year}.xml": xml}  # CDC's own odd name


def _zip(path: Path, members: dict[str, str]) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, text in members.items():
            zf.writestr(name, text.encode("utf-8"))


def write_sample(raw_root: Path) -> list[Path]:
    """Write both sample snapshots under ``raw_root`` with manifests."""
    dirs = []
    for snap in SNAPSHOTS:
        d = Path(raw_root) / snap.isoformat()
        d.mkdir(parents=True, exist_ok=True)
        _zip(d / "ndctext.zip", ndc_zip(snap))
        if any(excluded_zip(snap)[n].count("\n") > 1 for n in excluded_zip(snap)):  # FDA never posts an empty one
            _zip(d / "ndc_excluded.zip", excluded_zip(snap))
        _zip(d / f"RxNorm_full_prescribe_{snap:%m%d%Y}.zip", rxnorm(snap))
        _zip(d / "Core_MEDRT_XML.zip", medrt(snap))
        _zip(d / f"desc{MESH_SAMPLE_YEAR}.zip", mesh_desc())
        (d / f"nadac_{snap.year}.csv").write_text(nadac(snap), newline="")
        (d / "doid.obo").write_text(doid(snap))
        year = ICD10CM_YEARS[snap]
        _zip(d / f"icd10cm-CodesDescriptions-{year}.zip", icd10cm_order(snap))
        if snap == SNAPSHOTS[0]:
            (d / "mondo.obo").write_text(mondo())  # the second snapshot reuses this one
            _zip(d / f"icd10cm-Table-and-Index-{year}.zip", icd10cm_tabular(snap))
            (d / "nsde.csv").write_text(nsde(), newline="")
            (d / "asp_payment_limit_2026q4.csv").write_text(asp_payment_limit(), newline="")
            (d / "asp_ndc_hcpcs_2026q4.csv").write_text(asp_ndc_hcpcs(), newline="")
            (d / "mdrp_product.csv").write_text(mdrp_product(), newline="")
            (d / "sdud_2025.csv").write_text(sdud(), newline="")
            _zip(d / f"supp{MESH_SAMPLE_YEAR}.zip", mesh_supp())  # the second snapshot reuses this one
        register_local(d, snap)
        dirs.append(d)
    return dirs
