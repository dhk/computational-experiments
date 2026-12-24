# Linking drugs to conditions: MED-RT indications (proposal)

Status: proposal, 2026-12-14. Nothing built, loaded or published. Asked by the owner on 2026-12-13 after he noticed the dataset has no ICD-10 codes.

## Recommendation

1. **Add MED-RT's `may_treat` and `may_prevent` links, keyed on RxNorm ingredient, with diseases as MeSH descriptors.** It is the only open source that says what a drug is used for, and it joins on the RxCUIs we already load.
2. **Take it from NCI EVS's monthly MED-RT release, not from the UMLS and not by calling RxClass per drug.** The EVS file is one versioned download with no UMLS licence attached; RxClass is a per-drug API.
3. **Leave out `CI_with` (contraindications) and `may_diagnose`.** Contraindications are clinical safety content, which the dataset leaves out on purpose; publishing them without a clinician's framing invites misuse. `may_diagnose` is 157 links for diagnostic agents and adds little.
4. **No ICD-10 for now.** No licence-free MeSH-to-ICD-10-CM mapping of useful coverage exists (section 4). Revisit only if a story needs ICD-10 codes rather than condition names.

## 1. Licence

| Question | Finding | Source |
|---|---|---|
| Who makes MED-RT | U.S. Department of Veterans Affairs, Veterans Health Administration; changes overseen by an interagency group including VA, FDA, NLM, NCI and CMS | [MED-RT documentation](https://www.lhncbc.nlm.nih.gov/RxNav/assets/publications/MED-RT_Documentation.pdf) |
| Copyright | "MED-RT has no copyright acknowledgement required. However, users must adhere to the UMLS license." Licensing and intellectual-property fields are blank. | [HL7 Terminology, MED-RT](https://terminology.hl7.org/en/ECS_MR-MEDRT.html) |
| UMLS restriction | The UMLS 2026AA licence appendix lists MED-RT with no restriction category, i.e. only the licence's general terms; compare ICD-10-CM, which carries category 4 for U.S. users | [UMLS licence appendix](https://nlm.nih.gov/research/umls/knowledge_sources/metathesaurus/release/license_agreement_appendix.html) |
| Disease names (MeSH) | "NLM freely provides MeSH data." Republishers must credit NLM, not imply endorsement, and keep current or name the MeSH version used. | [NLM MeSH terms](https://www.nlm.nih.gov/databases/download/terms_and_conditions_mesh.html) |

**Reading.** MED-RT is a VA work, so it is a U.S. Government work with no U.S. copyright ([17 U.S.C. § 105](https://www.law.cornell.edu/uscode/text/17/105)), the same footing as the FDA and CMS files we already republish under CC BY 4.0. The HL7 line about the UMLS licence applies to copies taken from the UMLS; we would take ours from NCI EVS, so no UMLS licence is involved. MeSH's conditions (credit NLM, no endorsement, state the version) are already met by our credit line once the MeSH version is added. *Inference, not legal advice.*

**Not confirmed:** I could not read the NCI EVS download folder itself (the page needs JavaScript, and this environment's network blocks NIH hosts), so I have not seen whether VA puts its own terms beside the files. The first lobster check in section 5 lists the folder.

## 2. What it contains

- **Shape.** Drugs are RxNorm concepts: "The code in source for RxNorm namespace concepts is the RxCUI." Most associations start from generic ingredients (RxNorm `IN`). Diseases are MeSH descriptors, "mostly … from the diseases ("C" tree)" ([MED-RT documentation](https://www.lhncbc.nlm.nih.gov/RxNav/assets/publications/MED-RT_Documentation.pdf); [RxNav, MED-RT transition](https://lhncbc.nlm.nih.gov/RxNav/news/MEDRT_transition.html)).
- **Size.** In the UMLS copy: `may_treat` 14,779, `may_prevent` 2,620, `may_diagnose` 157, contraindicated-with-disease 11,322 ([UMLS MED-RT statistics](https://www.nlm.nih.gov/research/umls/sourcereleasedocs/current/MED-RT/stats.html)). The 2026.07.06 release has 3,695 MED-RT concepts ([release notes](https://evs.nci.nih.gov/ftp1/MED-RT/Archive/MEDRT_Release_Notes_2026.07.06.txt)).
- **Meaning.** MED-RT defines `may_treat` as the "therapeutic use or indication of an ingredient". It does not say these match FDA labelling, so the public description must say "may treat (VA MED-RT)", never "approved for".

## 3. How to get it and how often

| Route | Use | Notes |
|---|---|---|
| NCI EVS release folder | **Pick** | Monthly files in MED-RT custom XML; MED-RT "is published ten times per calendar year", with combined Dec/Jan and Aug/Sep releases ([documentation](https://www.lhncbc.nlm.nih.gov/RxNav/assets/publications/MED-RT_Documentation.pdf); [HL7 page](https://terminology.hl7.org/en/ECS_MR-MEDRT.html) gives the folder as `https://evs.nci.nih.gov/ftp1/MED-RT/`). The folder page is a JavaScript app, so fetch the fixed name `Core_MEDRT_XML.zip`, which holds the current release and is overwritten each month; the version is in the inner names `Core_MEDRT_YYYY.MM.DD_XML.xml`, and old releases are `Archive/Core_MEDRT_YYYY.MM.DD_XML.zip` ([documentation, table 1](https://evs.nci.nih.gov/ftp1/MED-RT/MED-RT%20Documentation.pdf); [UMLS source page](https://www.nlm.nih.gov/research/umls/sourcereleasedocs/current/MED-RT/sourcerepresentation.html)). |
| RxClass API | No | Free, 20 requests a second, NLM attribution requested, caching advised; one call per drug and no versioned snapshot ([RxNav terms](https://lhncbc.nlm.nih.gov/RxNav/TermsofService.html)) |
| UMLS | No | Needs a UMLS licence, against the licence-free decision in [001-ndc-public-dataset.md](001-ndc-public-dataset.md) |

It fits the weekly refresh: a new MED-RT file appears about monthly and is skipped otherwise.

## 4. ICD-10: no licence-free link worth having

- **UMLS MeSH-to-ICD-10-CM**: the standard path, but it needs a UMLS licence, and the UMLS lists ICD-10-CM at category 4 for U.S. users ([licence appendix](https://nlm.nih.gov/research/umls/knowledge_sources/metathesaurus/release/license_agreement_appendix.html)).
- **Mondo** (CC BY 4.0, [HL7 page](https://terminology.hl7.org/en/ECS_MR-MONDO.html)) cross-references both MeSH and ICD-10-CM, but its own report shows 2,125 of 81,678 ICD-10-CM codes mapped ([mondo-ingest report](https://monarch-initiative.github.io/mondo-ingest/reports/unmapped/)).
- **Human Disease Ontology** is CC0 and carries "more than 37000 vocabulary cross mappings" across all vocabularies ([NAR 2024](https://academic.oup.com/nar/article/52/D1/D1305/7416378)); I found no figure for its ICD-10-CM share.

Either ontology could join MeSH to ICD-10-CM through a shared disease, but coverage would be partial and the path two hops long. Measure it before promising it.

## 5. Plan if approved

**A. Check on lobster (read-only, small download).** List the EVS folder and note any terms file; fetch the current release; count how many ingredients with at least one current NDC in our data have a `may_treat` link. Report the count before writing code.

**B. Build** (separate PR):

- `bronze.medrt_*`: the XML as delivered.
- `silver.medrt_indication`: `rxcui` (ingredient), `relation` (`may_treat` or `may_prevent`), `mesh_descriptor_id`, `condition_name`, `medrt_version`, `mesh_version`, with SCD type 2 like the other link tables.
- `gold.dim_condition` (MeSH descriptor) and `gold.bridge_ingredient_condition`; drug-level answers go package → product → RxNorm `has_ingredient` → ingredient → condition, using `RXNREL`, which we already load.
- Credit line gains "VA MED-RT" and the MeSH version.

Phase B needs the owner's yes after phase A's count.

## 6. Phase A result (lobster, 2026-12-14)

Run with `scripts/medrt_coverage.py` against MED-RT release 2026.11.02 (`Core_MEDRT_2026.11.02_XML.xml`, 45.6 MB) and RxNorm silver partition 2026-12-08. That is the newest RxNorm partition: the 2026-12-13 refresh found RxNorm unchanged and wrote none.

| Measure | Count | Share |
|---|---:|---:|
| MED-RT `may_treat` links, RxNorm to MeSH | 15,429 | |
| MED-RT `may_prevent` links, RxNorm to MeSH | 2,703 | |
| Together: links / ingredients / MeSH conditions | 18,132 / 5,074 / 1,501 | |
| Our current ingredients (IN, PIN, MIN) reached from an NDC | 5,101 | |
| ...with a MED-RT link | 3,421 | 67% |
| Current NDC packages with an RxCUI | 240,242 | |
| ...reaching a MED-RT link | 230,474 | 96% |
| Current NDC products (first 9 digits) with an RxCUI | 115,292 | |
| ...reaching a MED-RT link | 110,030 | 95% |
| MED-RT ingredients not in our RxNorm data | 1,432 | |

What it means:

- Where a package has an RxCUI, MED-RT covers it almost always (96%). The limit is upstream: only 240,242 of roughly 675,000 current packages have an RxCUI at all, so about a third of all current packages would carry a condition. Closing that gap is a separate question about the NDC-to-RxNorm bridge, not about MED-RT.
- The 1,432 MED-RT ingredients missing from our data were not examined; they do not reduce coverage of our packages.
- The release also holds `CI_with` (11,554), SNOMED CT links and class relations (`has_MoA`, `has_PE`, `has_TC`). The build keeps only `may_treat` and `may_prevent` from RxNorm to MeSH; SNOMED CT stays out under the licence-free rule.
- The release's own text files hold no licence terms: a case-insensitive search of every `.txt` file in the unzipped release for licen, copyright, terms of use and restrict found nothing (lobster, 2026-12-14). The XML and the bundled documentation PDF were not searched; section 1's sources still govern.

