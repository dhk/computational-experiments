# Third-party assets

`us-states-10m.json` is `states-10m.json` from [us-atlas](https://github.com/topojson/us-atlas) 3.0.1
(npm), a TopoJSON redistribution of the US Census Bureau's 2017 cartographic state boundaries.
Copyright 2013-2019 Michael Bostock, ISC licence:

> Permission to use, copy, modify, and/or distribute this software for any purpose
> with or without fee is hereby granted, provided that the above copyright notice
> and this permission notice appear in all copies.
>
> THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH
> REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY AND
> FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT,
> INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM LOSS
> OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR OTHER
> TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR PERFORMANCE OF
> THIS SOFTWARE.

The viewer loads [deck.gl](https://deck.gl) 9.4.1 (MIT) and
[topojson-client](https://github.com/topojson/topojson-client) 3.1.0 (ISC) from unpkg.com at run time.

The page is styled with the [DHK design system](https://www.dhk.io/design-system.md) 2.0.1 and loads
[DM Mono](https://fonts.google.com/specimen/DM+Mono) (SIL Open Font License 1.1) from Google Fonts.

The optional background map, off by default, loads tiles at run time from
[OpenStreetMap](https://www.openstreetmap.org/copyright) (© OpenStreetMap contributors, ODbL) or
[USGS The National Map](https://www.usgs.gov/faqs/what-are-terms-uselicensing-map-services-and-data-national-map)
shaded relief (public domain). See `docs/basemaps.md`.
