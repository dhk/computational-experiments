"""Read-only: how many of our current NDCs reach a MED-RT may_treat / may_prevent link.

Usage: python -I medrt_coverage.py <folder with the unzipped MED-RT XML> <NDC data folder>
Reads the MED-RT XML and our silver/gold parquet; writes nothing.
"""
import collections
import glob
import os
import sys
import xml.etree.ElementTree as ET

import duckdb

xml_dir, data = sys.argv[1], sys.argv[2]
xmls = sorted(glob.glob(os.path.join(xml_dir, "**", "*.xml"), recursive=True), key=os.path.getsize)
if not xmls:
    sys.exit(f"no .xml file under {xml_dir}")
xml = xmls[-1]
print(f"MED-RT file: {xml} ({os.path.getsize(xml):,} bytes)")

tag = lambda e: e.tag.rsplit("}", 1)[-1]
tops, kinds, rows, sample = collections.Counter(), collections.Counter(), [], None
for _, el in ET.iterparse(xml, events=("end",)):
    t = tag(el)
    tops[t] += 1
    if t == "association":
        d = {tag(c): (c.text or "").strip() for c in el}
        sample = sample or d
        kinds[(d.get("name"), d.get("from_namespace"), d.get("to_namespace"))] += 1
        if d.get("name") in ("may_treat", "may_prevent"):
            rows.append((d.get("name"), d.get("from_namespace", ""), d.get("from_code", ""),
                         d.get("to_namespace", ""), d.get("to_code", ""), d.get("to_name", "")))
        el.clear()
if sample is None:
    print("No <association> elements. Most common tags:", tops.most_common(15))
    sys.exit("Paste this output back: the file layout is not the one expected.")
print("First association's fields:", sample)
print("Associations by (name, from, to):")
for k, n in kinds.most_common(20):
    print(f"  {n:>7,}  {k}")

con = duckdb.connect()
con.execute("create table medrt(rel varchar, from_ns varchar, rxcui varchar, to_ns varchar, mesh varchar, condition varchar)")
con.executemany("insert into medrt values (?, ?, ?, ?, ?, ?)", rows)
con.execute("create table medrt_rx as select * from medrt where lower(from_ns) like '%rxnorm%'")

gold, silver = os.path.join(data, "gold"), os.path.join(data, "silver")
rel_parts = sorted(glob.glob(os.path.join(silver, "rxnorm_relationship", "*", "data.parquet")))
if not rel_parts:
    sys.exit(f"no silver/rxnorm_relationship partitions under {data}")
print(f"RxNorm relationships from: {rel_parts[-1]}")
con.execute(f"create view rel as select rxcui1, rela, rxcui2 from read_parquet('{rel_parts[-1]}')")
con.execute(f"create view concept as select rxcui, tty from read_parquet('{gold}/dim_rxnorm_concept.parquet') where is_current")
con.execute(f"create view ndc as select distinct ndc11, rxcui from read_parquet('{gold}/bridge_ndc_rxcui.parquet') where is_current")

# Walk from each NDC's RxCUI to its ingredients, either direction, up to three steps.
con.execute("""
create table walk as
with recursive edges as (
    select rxcui1 as a, rxcui2 as b from rel where rela in
      ('has_ingredient','ingredient_of','has_ingredients','ingredients_of','has_precise_ingredient',
       'precise_ingredient_of','tradename_of','has_tradename','consists_of','constitutes','form_of','has_form')
    union select rxcui2, rxcui1 from rel where rela in
      ('has_ingredient','ingredient_of','has_ingredients','ingredients_of','has_precise_ingredient',
       'precise_ingredient_of','tradename_of','has_tradename','consists_of','constitutes','form_of','has_form')),
w(start, node, depth) as (
    select distinct rxcui, rxcui, 0 from ndc
    union select w.start, e.b, w.depth + 1 from w join edges e on e.a = w.node where w.depth < 3)
select distinct w.start, w.node as ingredient
from w join concept c on c.rxcui = w.node and c.tty in ('IN', 'PIN', 'MIN')
""")

q = lambda s: con.execute(s).fetchone()
print()
print("MED-RT may_treat/may_prevent links from RxNorm:", q("select count(*), count(distinct rxcui), count(distinct mesh) from medrt_rx"),
      "(links, ingredients, MeSH conditions)")
print("Our current RxNorm ingredients (IN/PIN/MIN) reached from an NDC:", q("select count(distinct ingredient) from walk")[0])
print("  ...of which have a MED-RT link:", q("select count(distinct ingredient) from walk where ingredient in (select rxcui from medrt_rx)")[0])
print("Current NDC packages with an RxCUI:", q("select count(distinct ndc11) from ndc")[0])
print("  ...that reach a MED-RT link:", q("""select count(distinct n.ndc11) from ndc n join walk w on w.start = n.rxcui
                                             where w.ingredient in (select rxcui from medrt_rx)""")[0])
print("Current NDC products (first 9 digits) with an RxCUI:", q("select count(distinct substr(ndc11, 1, 9)) from ndc")[0])
print("  ...that reach a MED-RT link:", q("""select count(distinct substr(n.ndc11, 1, 9)) from ndc n join walk w on w.start = n.rxcui
                                             where w.ingredient in (select rxcui from medrt_rx)""")[0])
print("MED-RT RxNorm ingredients not in our RxNorm data:", q("select count(distinct rxcui) from medrt_rx where rxcui not in (select rxcui from concept)")[0])
