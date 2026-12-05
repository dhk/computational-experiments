"""FCC Universal Licensing System (ULS) licence files: what radiates from a structure.

The ASR files say where structures are. ULS licence records say which licensed
antennas sit on them, which way they point and on what frequencies, and which
microwave paths join them. This package ingests the record types needed for
that (HD, EN, LO, AN, FR, PA, EM) through the same bronze, silver and gold
layers as the ASR pipeline, and links them to ASR structures by registration
number. See issue #7.
"""
