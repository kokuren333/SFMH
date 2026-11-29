"""WS-6: the writing fragments of writing_skills, wired into the SFMH prompts.

The model calls cannot read the skills, so the caller inserts one runtime
fragment (``writing_skills/fragments/*.ja.md``) into the prompt, in the
composition order of contract-writing 10 節 3 / G3 の 4::

    ① harness contract rules (facts, numbers D-67, page shape D-68, F-5 and
      core-subject, "the fact rules come first")  -- written in the template
    ② one writing fragment (line tags ``<!-- … -->`` removed)  -- {{writing_fragment}}
    ③ the values SFMH sets (contract-sfmh 「値の受け口に渡す値」)  -- {{writing_values}}
    → the task (input, slots, blocks, output) and {{input_text}}

Where the fragments are read from (one place):

* env ``SFMH_WRITING_SKILLS_DIR`` = the writing_skills folder (the one holding
  ``VERSION.json`` and ``fragments/``), else
* ``[writing_skills] dir`` of the config (relative to the sfmh root); when the
  passed config has no such table (partial configs of the tests), the same key
  of ``config/sfmh.toml``.

``.claude/skills/`` (the synced copy of the skills) is never used: it has no
fragments. A missing folder, fragment or VERSION.json raises
:class:`WritingSkillsError` with the searched path; nothing silently continues
without a fragment.

Only the values that contract-sfmh sets are passed (③). The unset value slots
(number of leads, amount of emphasis, length target) are not passed and no
value is invented here (contract-review-gate G-9).

The prompt body is never recorded; :func:`stamp` gives the writing_skills
version and ``name@sha256[:12]`` of the fragments used (draft meta, S8 output).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from harness import util

ENV = "SFMH_WRITING_SKILLS_DIR"
CONFIG_FILE = util.ROOT / "config" / "sfmh.toml"

WRITE = "write.textbook.ja.md"   # write_article, write_repair
REVIEW = "review.ja.md"          # review_write
FRAGMENT_NAMES = (WRITE, REVIEW)

_TAG = re.compile(r" ?<!--.*?-->")


class WritingSkillsError(RuntimeError):
    """The writing_skills folder, a fragment or VERSION.json cannot be read."""


@dataclass(frozen=True)
class Fragment:
    name: str
    path: Path
    text: str        # tags removed: what goes into the prompt
    sha12: str       # sha256 of the stored file (tags included), first 12 hex digits
    version: str     # writing_skills VERSION.json "version"

    @property
    def mark(self) -> str:
        return f"{self.name}@{self.sha12}"


def strip_tags(text: str) -> str:
    """Remove the line tags (`` <!-- 条: … -->``, `` <!-- 条なし: … -->``)."""
    return _TAG.sub("", text)


def locate(config: Mapping[str, Any] | None = None, *, env: Mapping[str, str] | None = None) -> tuple[Path, str]:
    """``(writing_skills folder, where the location came from)``."""
    env = os.environ if env is None else env
    override = (env.get(ENV) or "").strip()
    if override:
        return Path(override).resolve(), f"環境変数 {ENV}={override}"
    table = (config or {}).get("writing_skills") if isinstance(config, Mapping) else None
    source = "渡された設定の [writing_skills] dir"
    if not isinstance(table, Mapping):
        try:
            with CONFIG_FILE.open("rb") as fh:
                table = tomllib.load(fh).get("writing_skills")
        except (OSError, ValueError) as exc:
            raise WritingSkillsError(
                f"writing_skills: 設定 {CONFIG_FILE} を読めません（{type(exc).__name__}）。"
                f"[writing_skills] dir を設定するか、環境変数 {ENV} に writing_skills のフォルダを指定してください") from None
        source = f"{CONFIG_FILE} の [writing_skills] dir"
    rel = table.get("dir") if isinstance(table, Mapping) else None
    if not isinstance(rel, str) or not rel.strip():
        raise WritingSkillsError(
            f"writing_skills: {source} がありません。[writing_skills] dir（sfmh のルートからの相対）を設定するか、"
            f"環境変数 {ENV} に writing_skills のフォルダを指定してください")
    return (util.ROOT / rel).resolve(), f"{source} = {rel!r}"


_cache: dict[tuple[str, str], Fragment] = {}


def clear_cache() -> None:
    _cache.clear()


def load(name: str, config: Mapping[str, Any] | None = None, *, env: Mapping[str, str] | None = None) -> Fragment:
    if name not in FRAGMENT_NAMES:
        raise WritingSkillsError(f"writing_skills: SFMH が使わない断片です: {name!r}")
    base, source = locate(config, env=env)
    key = (str(base), name)
    if key in _cache:
        return _cache[key]
    if not base.is_dir():
        raise WritingSkillsError(f"writing_skills: フォルダが見つかりません: {base}（{source}）")
    version_file = base / "VERSION.json"
    try:
        version = json.loads(version_file.read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError) as exc:
        raise WritingSkillsError(
            f"writing_skills: VERSION.json を読めません: {version_file}（{source}、{type(exc).__name__}）") from None
    if not isinstance(version, str) or not version.strip():
        raise WritingSkillsError(f"writing_skills: VERSION.json に version がありません: {version_file}")
    path = base / "fragments" / name
    try:
        raw = path.read_bytes()
    except OSError:
        raise WritingSkillsError(f"writing_skills: 断片が見つかりません: {path}（{source}）") from None
    text = strip_tags(raw.decode("utf-8").replace("\r\n", "\n")).strip()
    if not text:
        raise WritingSkillsError(f"writing_skills: 断片が空です: {path}")
    frag = Fragment(name=name, path=path, text=text, sha12=hashlib.sha256(raw).hexdigest()[:12], version=version)
    _cache[key] = frag
    return frag


def stamp(*fragments: Fragment) -> dict:
    """What is recorded (no prompt body): ``{"version", "fragments": ["name@sha12", ...]}``."""
    return {"version": fragments[0].version if fragments else None,
            "fragments": [f.mark for f in fragments]}


# ---------------------------------------------------------------------------
# ③ The values SFMH passes (contract-sfmh 「値の受け口に渡す値」, contract-writing 6 節)
# ---------------------------------------------------------------------------

# Each line: (受け口, 値, 参照する条). Only slots with a value in the contracts.
# Unset (not passed): 核の数の上限、強調の量の上限、字数の目安 (contract-sfmh, G2 の 8).
VALUES: tuple[tuple[str, str, str], ...] = (
    ("読み手の水準と目的",
     "医学生〜医学に興味のある大学生が追える密度で、平易な日本語で書く。「全部入り」にしない。"
     "目的は、記事トップだけで問いへの答えが分かること", "M-2 の 1・2"),
    ("種別", "物語以外（教科書仕立て）", "M-3 の 2"),
    ("出力言語", "日本語", "contract-writing 6 節"),
    ("文末", "です・ます を基調とする", "contract-writing 6 節"),
    ("用語の説明の置き方",
     "ページ末尾の用語集に分ける（語の見出しと 1〜2 文の定義）。本文の中に用語の説明を差し込まない。"
     "1 記事 15 語まで（載せる語は記事特有の専門語だけ）", "M-6"),
    ("数字の書き方", "① の「数字の提示の規則」と「数値の書き方（数値参照）」に従う", "contract-facts F-4、M-7"),
    ("格下げできないもの",
     "結論の最小の留保（対象集団、日本の承認状態）、禁忌・重大な害（記事トップに書く）。"
     "基づく版の年・害の情報が不足していること・未取得の一次情報は機械が決まった場所に表示するので、本文に書き足さない", "M-2 の 3、M-8"),
    ("入口のページ", "記事トップ（ここだけで問いへの答えが分かるようにする）", "M-2 の 1、M-3"),
    ("出典表示の集約の単位",
     "機械が章の末尾にまとめて 1 回付ける（例外はキーナンバーの数字の直後と結論の決定的な文）。"
     "管轄タグは初出と出典一覧だけ。本文に引用番号や管轄タグを手で書かない", "M-5"),
)
UNSET = ("核の数の上限", "強調の量の上限", "字数の目安")


def values_text() -> str:
    """③ as prompt text (the heading is in the template)."""
    return "\n".join(f"- {slot}: {value}" for slot, value, _ref in VALUES)


def prompt_variables(name: str, config: Mapping[str, Any] | None = None) -> tuple[dict, dict]:
    """``(template variables, record stamp)`` for one prompt that takes fragment ``name``."""
    frag = load(name, config)
    return {"writing_fragment": frag.text, "writing_values": values_text()}, stamp(frag)
