"""Autoescaped Jinja layout and the SFSH relative-root convention."""

import re
from pathlib import Path, PurePosixPath

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape
from markupsafe import Markup

from harness.util import ROOT
from .models import BuildError

TEMPLATE_DIR = ROOT / "templates" / "site"


def safe_path(path: str) -> str:
    """Accept portable output routes only, including when read from a manifest."""
    if (not isinstance(path, str) or not path or "\\" in path or
            not re.fullmatch(r"[a-zA-Z0-9_./-]+", path) or
            any(part in {"", ".", ".."} for part in path.split("/")) or
            PurePosixPath(path).is_absolute()):
        raise BuildError("Unsafe output path")
    return path


def prefix_for(path: str) -> str:
    return "../" * (len(safe_path(path).split("/")) - 1) or "./"


def base_path(config: dict) -> str:
    value = config["site"]["base_path"]
    if value == "/":
        return value
    if not re.fullmatch(r"/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+/?", value):
        raise BuildError("site.base_path must be a local absolute directory path")
    return value.rstrip("/") + "/"


def environment(template_dir: Path = TEMPLATE_DIR) -> Environment:
    return Environment(loader=FileSystemLoader(str(template_dir)),
                       autoescape=select_autoescape(("html", "xml"), default=True),
                       undefined=StrictUndefined, keep_trailing_newline=True,
                       newline_sequence="\n")


class Layout:
    def __init__(self, config: dict, template_dir: Path = TEMPLATE_DIR):
        self.config = config
        self.env = environment(template_dir)
        self.root404 = base_path(config)

    def render(self, path: str, title: str, *, template: str = "base.html",
               body: str = "", search: bool = False, **context) -> str:
        # Only renderer-produced page fragments cross this explicit HTML boundary.
        # Titles, dates, names and all template metadata remain autoescaped.
        return self.env.get_template(template).render(
            title=title, body=Markup(body),
            prefix=self.root404 if path == "404.html" else prefix_for(path),
            site_title=self.config["site"]["build"]["site_title"],
            lang=self.config["site"]["build"]["lang"],
            noindex=self.config["site"]["noindex"], search=search, **context)

