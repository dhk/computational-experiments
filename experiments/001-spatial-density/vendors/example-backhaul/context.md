# Backhaul hops: context for agents

This is the example vendor's own document. Its format and content are the vendor's
choice; the run copies it unchanged.

## Terms

- **Hop:** one licensed microwave path (`uls_fact_microwave_path`) whose transmitting and
  receiving ends both resolve to a registered structure (`transmit_structure_sk` and
  `receiver_structure_sk` both set).
- **Unanchored path:** a licensed path with at least one end not on a registered
  structure. Most short structures need no registration, so this is common and is not
  an error. It is left out of `backhaul_hops` on purpose.
- **Crossing hop:** a hop whose two structures are in different states.

## How to answer with these views

- "How many backhaul hops are there in Texas?" Read `backhaul_hops_by_state` where
  `transmit_state = 'TX'`.
- "Which hops are longest?" Order `backhaul_hops` by `length_km`. The length is
  great-circle between the filed endpoints, not a measured link.
- Say "licensed hops", not "working links": these are filings.
