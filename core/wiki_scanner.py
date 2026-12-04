"""Search local Markdown notes for concepts already present in a personal wiki."""

from __future__ import annotations

import re
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from core.config import PROJECT_ROOT, get_wiki_root_raw


# Load the project's own configuration independently of the MCP client's cwd.
load_dotenv(Path(__file__).resolve().parent.parent / ".env")


def _matches(text: str, concept: str) -> bool:
    concept = concept.strip()
    if not concept:
        return False
    return re.search(r"(?<!\w)" + re.escape(concept) + r"(?!\w)", text, re.IGNORECASE) is not None


def _summary(content: str, concept: str, max_chars: int = 700) -> str:
    lines = [line.strip() for line in content.splitlines() if line.strip()]
    title = next((line.lstrip("# ").strip() for line in lines if line.startswith("#")), "")
    wikilinks = sorted(set(re.findall(r"\[\[([^\]|#]+)", content)))
    relevant = [line for line in lines if _matches(line, concept) and not line.startswith("#")]
    parts = ([title] if title else []) + relevant[:4]
    if wikilinks:
        parts.append("Linked concepts: " + ", ".join(wikilinks[:12]))
    result = "\n".join(parts) or "No matching summary available."
    return result[:max_chars]


def _expand_keywords(concepts: list[str]) -> list[str]:
    variants: list[str] = []
    for concept in concepts:
        cleaned = concept.strip()
        if not cleaned:
            continue
        for variant in (
            cleaned,
            re.sub(r"\s+", " ", cleaned),
            re.sub(r"[-_]", " ", cleaned),
            re.sub(r"[\s-]+", "_", cleaned),
        ):
            if variant and variant.casefold() not in {item.casefold() for item in variants}:
                variants.append(variant)
    return variants


def scan_wiki_detailed(
    wiki_dir: str | Path | None,
    concepts: list[str],
) -> tuple[list[dict[str, Any]], str]:
    """Scan a Wiki and return note matches together with human-readable diagnostics."""
    configured_path = get_wiki_root_raw()
    raw_path = str(wiki_dir) if wiki_dir is not None else configured_path
    if wiki_dir is None and configured_path:
        wiki_dir = configured_path
    if wiki_dir is None:
        configured_value = raw_path or "\u672a\u914d\u7f6e"
        return [], f"\u672a\u68c0\u6d4b\u5230\u6709\u6548\u7684 WIKI_ROOT_DIR\uff0c\u5f53\u524d\u8def\u5f84\u914d\u7f6e\u4e3a: {configured_value}\u3002"

    raw_path = str(wiki_dir)
    expanded_path = os.path.expanduser(raw_path)
    root = Path(expanded_path)
    if not root.is_absolute():
        root = PROJECT_ROOT / root
    root = root.resolve()
    if not root.is_dir():
        return [], f"\u672a\u68c0\u6d4b\u5230\u6709\u6548\u7684 WIKI_ROOT_DIR\uff0c\u5f53\u524d\u8def\u5f84\u914d\u7f6e\u4e3a: {raw_path}\uff08\u89e3\u6790\u540e: {root}\uff09\u3002"

    markdown_files = sorted(path for path in root.rglob("*") if path.is_file() and path.suffix.casefold() == ".md")
    expanded_keywords = _expand_keywords(concepts)
    normalized = [concept.strip() for concept in concepts if concept.strip()]
    keyword_variants = {concept: _expand_keywords([concept]) for concept in normalized}

    notes: list[dict[str, str | list[str]]] = []
    for path in markdown_files:
        try:
            content = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        links = re.findall(r"\[\[([^\]|#]+)", content)
        matched = [
            concept for concept in normalized
            if any(_matches(content, keyword) for keyword in keyword_variants[concept])
            or any(_matches(link, keyword) for link in links for keyword in keyword_variants[concept])
            or any(_matches(path.stem, keyword) for keyword in keyword_variants[concept])
        ]
        if matched:
            notes.append({
                "path": str(path),
                "title": next((line.lstrip("# ").strip() for line in content.splitlines() if line.startswith("#")), path.stem),
                "matched_concepts": matched,
                "summary": _summary(content, matched[0]),
            })
    if notes:
        diagnostic = f"\u5df2\u626b\u63cf\u672c\u5730\u76ee\u5f55: {root}\uff08\u5171\u53d1\u73b0 {len(markdown_files)} \u4e2a .md \u6587\u4ef6\uff09\uff0c\u547d\u4e2d {len(notes)} \u7bc7\u7b14\u8bb0\u3002"
    else:
        diagnostic = (
            f"\u5df2\u626b\u63cf\u672c\u5730\u76ee\u5f55: {root}\uff08\u5171\u53d1\u73b0 {len(markdown_files)} \u4e2a .md \u6587\u4ef6\uff09\uff0c"
            f"\u5c1d\u8bd5\u5339\u914d\u7684\u5173\u952e\u8bcd\u53d8\u4f53: {expanded_keywords}\uff0c\u5747\u672a\u547d\u4e2d\u3002"
        )
    return notes, diagnostic


def scan_wiki(wiki_dir: str | Path | None, concepts: list[str]) -> list[dict[str, str | list[str]]]:
    """Return matching notes, or an empty list when the optional Wiki is unavailable."""
    notes, _diagnostic = scan_wiki_detailed(wiki_dir, concepts)
    return notes
