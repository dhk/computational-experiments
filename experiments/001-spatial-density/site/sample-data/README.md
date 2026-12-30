# Sample export

Made-up data: the synthetic ASR and ULS samples of Experiment 001 (`fccasr sample`, `fccasr uls-sample`),
built through every layer and exported with `fccasr site-export --out <this folder>`. Every structure,
call sign and owner here is invented. A build from this folder says so on every page and asks crawlers
to stay away.

Regenerate from `experiments/001-spatial-density`:

```
D=$(mktemp -d)/data
uv run fccasr --data "$D" sample && for s in 2026-11-22 2026-11-29; do uv run fccasr --data "$D" build $s; done
uv run fccasr --data "$D" uls-sample && for s in 2026-11-22 2026-11-29; do uv run fccasr --data "$D" uls-build $s; done
uv run fccasr --data "$D" site-export --out "$PWD/site/sample-data"
```
