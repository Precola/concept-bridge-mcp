"""Small, dependency-light clients for free scholarly APIs."""

from __future__ import annotations

import os
from typing import Any

import httpx


OPENALEX_URL = "https://api.openalex.org/works"
ARXIV_URL = "https://export.arxiv.org/api/query"
USER_AGENT = "ConceptBridge-ResearchTool/1.0"


def _abstract_from_inverted_index(index: dict[str, list[int]] | None, max_chars: int = 600) -> str:
    if not index:
        return ""
    positions = sorted((position, word) for word, offsets in index.items() for position in offsets)
    return " ".join(word for _, word in positions)[:max_chars]


def search_seminal_papers(query: str, limit: int = 5) -> list[dict[str, Any]]:
    """Search OpenAlex works ordered by citation count (highest first)."""
    if not query.strip():
        raise ValueError("query must not be empty")
    if not 1 <= limit <= 25:
        raise ValueError("limit must be between 1 and 25")
    headers = {"User-Agent": USER_AGENT}
    params: dict[str, str | int] = {
        "search": query,
        "sort": "cited_by_count:desc",
        "per-page": limit,
        "select": "title,publication_year,cited_by_count,authorships,abstract_inverted_index,doi",
    }
    mailto = os.getenv("OPENALEX_MAILTO")
    if mailto:
        params["mailto"] = mailto
    response = httpx.get(OPENALEX_URL, params=params, headers=headers, timeout=15.0)
    response.raise_for_status()
    results = []
    for work in response.json().get("results", []):
        authorships = work.get("authorships") or []
        results.append({
            "title": work.get("title") or "Untitled",
            "year": work.get("publication_year"),
            "citations": work.get("cited_by_count", 0),
            "authors": [entry.get("author", {}).get("display_name", "Unknown") for entry in authorships[:3]],
            "abstract": _abstract_from_inverted_index(work.get("abstract_inverted_index")),
            "doi": work.get("doi"),
            "source": "OpenAlex",
        })
    return results


def search_arxiv(query: str, limit: int = 5) -> list[dict[str, Any]]:
    """Search arXiv and normalize records to the common research result shape."""
    if not query.strip():
        raise ValueError("query must not be empty")
    if not 1 <= limit <= 25:
        raise ValueError("limit must be between 1 and 25")
    response = httpx.get(
        ARXIV_URL,
        params={"search_query": f'all:"{query}"', "start": 0, "max_results": limit, "sortBy": "relevance", "sortOrder": "descending"},
        headers={"User-Agent": USER_AGENT},
        timeout=20.0,
    )
    response.raise_for_status()
    import xml.etree.ElementTree as ET

    namespace = {"atom": "http://www.w3.org/2005/Atom"}
    root = ET.fromstring(response.text)
    results = []
    for entry in root.findall("atom:entry", namespace):
        published = entry.findtext("atom:published", default="", namespaces=namespace)
        results.append({
            "title": " ".join(entry.findtext("atom:title", default="", namespaces=namespace).split()),
            "year": int(published[:4]) if published[:4].isdigit() else None,
            "citations": None,
            "authors": [author.findtext("atom:name", default="", namespaces=namespace) for author in entry.findall("atom:author", namespace)[:3]],
            "abstract": " ".join(entry.findtext("atom:summary", default="", namespaces=namespace).split())[:600],
            "doi": None,
            "url": entry.findtext("atom:id", default="", namespaces=namespace),
            "source": "arXiv",
        })
    return results
