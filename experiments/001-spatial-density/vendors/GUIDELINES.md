# Guidelines for using a vendor view

This file ships with every vendor run. It is the fixed part: the vendor chooses what
its documents and views say, not these terms.

1. **Licence and credit.** The views are derived from *FCC Public Data: towers and
   microwave links* (github.com/dhk/computational-experiments, Experiment 001), licensed
   CC BY 4.0, from the FCC's Antenna Structure Registration and Universal Licensing
   System public access files, which are U.S. Government works in the public domain.
   Keep that credit with anything you publish from them. The vendor's own documents
   carry the licence the vendor gives in `run.json`.
2. **Not affiliated.** Neither this project nor the vendor is affiliated with or
   endorsed by the FCC.
3. **Names stay withheld.** Owner and licensee names are null where the filer may be
   a person (type Individual or not given). Do not try to recover them by joining to
   other data. Anyone who needs a name can follow `asr_record_url` or `uls_record_url`
   to the FCC's own public record.
4. **Filings, not a survey.** Say "registered" or "licensed", not "built" or "on air".
   Geometry is as filed: it does not model coverage.
5. **Pin the release.** Cite the snapshot dates in `run.json` and the release tag the
   inputs came from; a later snapshot gives different numbers.
6. **Report problems** at github.com/dhk/computational-experiments/issues, including a
   record that should be withheld.
