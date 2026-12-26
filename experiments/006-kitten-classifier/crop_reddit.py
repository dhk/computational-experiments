#!/usr/bin/env python3
"""Crop the Reddit footer bar ('Posted in r/kittens by u/...') off images.

The footer is label leakage: a classifier can read r/kittens instead of
seeing a kitten. Detection: per-row fraction of near-black pixels; the
footer band is mostly dark with white-text rows dipping, so find the split
in the bottom 18% maximising below-vs-above contrast.

Usage:
    python crop_reddit.py --images thumbs --out-dir cropped \
        --report crop-report.json
"""
import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image


def footer_top(im: Image.Image):
    a = np.asarray(im.convert("RGB")).astype(float)
    h = a.shape[0]
    darkfrac = (a.mean(axis=2) < 60).mean(axis=1)
    if darkfrac[-5:].mean() < 0.8:
        return None
    best, top = 0, None
    for t in range(int(h * 0.82), int(h * 0.97)):
        below = darkfrac[t:].mean()
        above = darkfrac[max(0, t - 25) : t].mean()
        score = below - above
        if below > 0.75 and score > best:
            best, top = score, t
    if top is None or best < 0.35:
        return None
    band = h - top
    if band < 0.03 * h or band > 0.18 * h:  # plausible footer: 3-18% of height
        return None
    return top


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--images", default="thumbs")
    ap.add_argument("--out-dir", default="cropped")
    ap.add_argument("--report", default="crop-report.json")
    args = ap.parse_args()

    here = Path(__file__).resolve().parent

    def resolve(p: str) -> Path:
        path = Path(p)
        return path if path.is_absolute() else here / path

    out_dir = resolve(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    report = []
    for f in sorted(resolve(args.images).glob("*.jpg")):
        im = Image.open(f)
        top = footer_top(im)
        if top:
            im.crop((0, 0, im.width, top)).save(out_dir / f.name, quality=92)
            report.append(
                {
                    "file": f.name,
                    "size": list(im.size),
                    "footer_top": top,
                    "cropped_px": im.height - top,
                    "pct": round(100 * (im.height - top) / im.height, 1),
                }
            )
        else:
            im.save(out_dir / f.name, quality=92)
            report.append({"file": f.name, "size": list(im.size), "footer_top": None})
    resolve(args.report).write_text(json.dumps(report, indent=1))
    cropped = [r for r in report if r["footer_top"]]
    print(f"{len(cropped)}/{len(report)} footers cropped")
    if cropped:
        print(f"pct range {min(r['pct'] for r in cropped)}-{max(r['pct'] for r in cropped)}")
    print("no footer:", [r["file"] for r in report if not r["footer_top"]])


if __name__ == "__main__":
    main()
