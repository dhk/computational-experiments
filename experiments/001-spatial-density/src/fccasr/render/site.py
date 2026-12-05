"""Write the viewer and its data files into one folder, ready to open or publish."""

from __future__ import annotations

import functools
import html
import http.server
import json
import shutil
from pathlib import Path

ASSETS = Path(__file__).resolve().parent / "assets"
STATIC = ("index.html", "us-states-10m.json", "NOTICE.md")


def write_site(out_dir: Path, towers: dict, beams: dict, canonical: str | None = None) -> list[Path]:
    """``canonical`` is the page's public address, for search engines; omit it for local use."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name in STATIC:
        if name == "index.html":
            page = (ASSETS / name).read_text(encoding="utf-8")
            tag = ""
            if canonical:
                u = html.escape(canonical, quote=True)
                tag = f'<link rel="canonical" href="{u}">\n<meta property="og:url" content="{u}">'
            (out_dir / name).write_text(page.replace("<!--canonical-->", tag), encoding="utf-8")
        else:
            shutil.copyfile(ASSETS / name, out_dir / name)
        written.append(out_dir / name)
    for name, payload in (("towers.json", towers), ("beams.json", beams)):
        p = out_dir / name
        p.write_text(json.dumps(payload, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
        written.append(p)
    return written


def serve(out_dir: Path, port: int = 8001) -> None:
    """Browsers refuse fetch() from file:// pages, so serve the folder over HTTP."""
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(out_dir))
    with http.server.ThreadingHTTPServer(("127.0.0.1", port), handler) as httpd:
        print(f"Serving {out_dir} at http://127.0.0.1:{port}/ (Ctrl+C to stop)")
        httpd.serve_forever()
