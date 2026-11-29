"""Full-page screenshots of the staging skin and of production, with headless Edge (CDP).

  python design/staging/shoot.py            # staging_* and before_* (8 PNGs)
  python design/staging/shoot.py --only staging

Both sites use relative paths (`./assets/...`, `../../assets/...`), so each is served from its own
root on a random localhost port. site_repo is only read. Output: design/screens/.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cdp  # noqa: E402

SFMH = HERE.parents[1]
SITES = {"staging": HERE / "site", "before": SFMH / "site_repo"}
OUT = SFMH / "design" / "screens"
PAGES = {"top": "", "article_pl1": "a/parkinson-mds-criteria/"}
WIDTHS = (1440, 390)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=sorted(SITES))
    ap.add_argument("--page", action="append", help="extra NAME=PATH pages to shoot")
    ap.add_argument("--crop", action="append", default=[],
                    help="close-up crops NAME=PATH|SELECTOR -> design/screens/crops/<site>_<NAME>_<w>.png")
    args = ap.parse_args(argv)
    pages = dict(PAGES)
    if args.crop and not args.page:
        pages = {}
    for item in args.page or []:
        name, _, path = item.partition("=")
        pages[name] = path
    OUT.mkdir(parents=True, exist_ok=True)
    with cdp.edge() as page:
        for label, root in SITES.items():
            if args.only and label != args.only:
                continue
            with cdp.serve(root) as base:
                for name, path in pages.items():
                    for w in WIDTHS:
                        page.goto(base + path, w)
                        png = page.full_page_png(w)
                        dest = OUT / f"{label}_{name}_{w}.png"
                        dest.write_bytes(png)
                        print(f"{dest.relative_to(SFMH)}  {len(png):,} bytes")
                for item in args.crop:
                    name, _, rest = item.partition("=")
                    path, _, selector = rest.partition("|")
                    for w in WIDTHS:
                        page.goto(base + path, w)
                        png = page.element_png(selector, w)
                        if png is None:
                            print(f"crop {name}: {selector!r} not found")
                            continue
                        dest = OUT / "crops" / f"{label}_{name}_{w}.png"
                        dest.parent.mkdir(exist_ok=True)
                        dest.write_bytes(png)
                        print(f"{dest.relative_to(SFMH)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
