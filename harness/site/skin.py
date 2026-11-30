"""Circuit White skin: color tokens, the skin/pixel CSS layers and the pixel-art assets (REQUIREMENTS §13, harness_contracts DESIGN_SPEC).

The build input is self-contained under templates/site/static/skin/ (synced from the design workshop
design/ by tools/sync_design_skin.py; tests/test_design_skin.py keeps the two equal):

  tokens.json        color tokens (source of the generated :root block)
  skin.css           color-only overrides (every color is a var())
  pixel.css          pixel-art wiring (no colors; url("pixel/<name>.png") only)
  pixel/manifest.json  the asset ledger: file name -> output route, bytes, sha256
  pixel/<name>.png, pixel/favicon.ico

assemble_css() turns the template sfmh.css into the published stylesheet exactly as the approved
staging did (design/staging/build_staging.py build_css): the first top-level :root block is replaced
by the :root generated from tokens.json, then skin.css and pixel.css are appended.
asset_files() returns the ledger's assets; only these binary outputs may leave the builder, and only
with the bytes the ledger names (sha256).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from harness import util
from .checks import contrast_ratio
from .layout import TEMPLATE_DIR
from .models import BuildError

SKIN_DIR = TEMPLATE_DIR / "static" / "skin"
LEDGER_PATH = SKIN_DIR / "pixel" / "manifest.json"
ASSET_BUDGET_BYTES = 300_000  # R-13-8; KB = 1000 bytes like the other size gates
# config [colors] key -> token. The existing check_colors gate reads config; both must agree.
CONFIG_TOKENS = {"background": "--color-bg", "surface": "--color-surface", "text": "--color-text",
                 "primary": "--color-accent", "soft_surface": "--color-soft-surface",
                 "warning": "--color-warning"}
_HEX = re.compile(r"#[0-9A-Fa-f]{6}")
_ROOT = re.compile(r"(?m)^:root\s*\{[^{}]*\}")
_GROUP_TITLES = {"core": "core (shared with SFSH)", "warning": "warning (FIXED, R-13-10; not themeable)",
                 "sfmh": "sfmh badges (certainty / japan / freshness)"}
_SIGNATURES = {".png": b"\x89PNG\r\n\x1a\n", ".ico": b"\x00\x00\x01\x00"}


def load_tokens(skin_dir: Path = SKIN_DIR) -> dict:
    try:
        return json.loads((skin_dir / "tokens.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BuildError("design tokens are missing or invalid") from exc


def check_tokens(data: dict, colors: dict) -> None:
    """Token values are #RRGGBB, warning values stay fixed, recorded pairs meet their threshold,
    and the config colors (the check_colors gate) name the same values."""
    tokens = data["tokens"]
    for name, token in tokens.items():
        if not _HEX.fullmatch(str(token.get("value", ""))):
            raise BuildError(f"design token {name} is not a #RRGGBB color")
    for name, value in data["warning"]["fixed"].items():
        if tokens.get(name, {}).get("value", "").upper() != value.upper():
            raise BuildError(f"warning token {name} must stay {value}")
    for key, name in CONFIG_TOKENS.items():
        if str(colors[key]).upper() != tokens[name]["value"].upper():
            raise BuildError(f"config colors.{key} differs from design token {name}")
    thresholds = data["thresholds"]
    for pair in data["pairs"]:
        need = thresholds.get(pair["kind"])
        if need is None:
            continue
        ratio = contrast_ratio(tokens[pair["fg"]]["value"], tokens[pair["bg"]]["value"])
        if ratio < need:
            raise BuildError(f"insufficient contrast: {pair['fg']} on {pair['bg']}")


def root_block(data: dict) -> str:
    """The :root block, byte-identical to design/tokens/tokens.css (check_contrast.py --css-out)."""
    groups: dict[str, list] = {}
    for name, token in data["tokens"].items():
        groups.setdefault(token["group"], []).append((name, token["value"]))
    out = [":root {"]
    for group in ("core", "warning", "sfmh"):
        if group in groups:
            out.append(f"  /* {_GROUP_TITLES[group]} */")
            out += [f"  {name}: {value};" for name, value in groups[group]]
    for title, key in (("aliases kept from the previous :root", "aliases"),
                       ("asset hooks (pixel art is added by the staging step; keep local paths only)", "assets"),
                       ("non-color tokens (unchanged)", "passthrough")):
        if data.get(key):
            out.append(f"  /* {title} */")
            out += [f"  {name}: {value};" for name, value in data[key].items()]
    out.append("}")
    return "\n".join(out)


def assemble_css(base_css: str, colors: dict, skin_dir: Path = SKIN_DIR) -> str:
    data = load_tokens(skin_dir)
    check_tokens(data, colors)
    match = _ROOT.search(base_css)
    if not match:
        raise BuildError("sfmh.css has no top-level :root block")
    parts = [(base_css[:match.start()] + root_block(data) + base_css[match.end():]).rstrip()]
    for layer in ("skin.css", "pixel.css"):
        try:
            text = (skin_dir / layer).read_text(encoding="utf-8")
        except OSError as exc:
            raise BuildError(f"design layer {layer} is missing") from exc
        parts.append(f"\n/* ===== {layer} ===== */\n" + text.strip())
    return "\n".join(parts) + "\n"


def load_ledger(skin_dir: Path = SKIN_DIR) -> dict:
    try:
        ledger = json.loads((skin_dir / "pixel" / "manifest.json").read_text(encoding="utf-8"))
        if ledger.get("version") != 1 or not isinstance(ledger.get("assets"), dict):
            raise ValueError
        return ledger
    except (OSError, ValueError) as exc:
        raise BuildError("design asset ledger is missing or invalid") from exc


def expected_route(name: str) -> str:
    """The only output route a ledger asset may take."""
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*\.(?:png|ico)", name):
        raise BuildError("invalid design asset name")
    return "favicon.ico" if name == "favicon.ico" else (
        f"assets/pixel/{name}" if name.endswith(".png") else "")


def asset_files(skin_dir: Path = SKIN_DIR) -> dict[str, bytes]:
    """Ledger assets as output route -> bytes, after checking route, sha256, signature and budget."""
    ledger = load_ledger(skin_dir)
    out, total = {}, 0
    for name, entry in sorted(ledger["assets"].items()):
        route = expected_route(name)
        if not route or entry.get("out") != route:
            raise BuildError(f"design asset {name} has an unexpected output route")
        try:
            data = (skin_dir / "pixel" / name).read_bytes()
        except OSError as exc:
            raise BuildError(f"design asset {name} is missing") from exc
        if util.sha256_bytes(data) != entry.get("sha256") or len(data) != entry.get("bytes"):
            raise BuildError(f"design asset {name} differs from its ledger entry")
        if not data.startswith(_SIGNATURES[Path(name).suffix]):
            raise BuildError(f"design asset {name} is not a {Path(name).suffix} file")
        total += len(data)
        out[route] = data
    if total > ASSET_BUDGET_BYTES:
        raise BuildError("design assets exceed the 300KB budget")
    return out
