"""stdio MCP server for local concept-lineage research workflows."""

from __future__ import annotations

import logging
import sys
from typing import Any
from xml.etree import ElementTree

import httpx
from mcp.server.fastmcp import FastMCP

from core.academic_api import search_arxiv, search_seminal_papers
from core.config import get_output_dir, get_wiki_root
from core.doc_manager import create_lineage_doc as write_lineage_doc
from core.doc_manager import patch_lineage_section as write_section
from core.doc_manager import read_current_doc as read_doc
from core.wiki_scanner import scan_wiki_detailed


logging.basicConfig(level=logging.INFO, stream=sys.stderr)
mcp = FastMCP("ConceptBridge")


def _gather_research_data(
    unknown_concept: str,
    known_concepts: list[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str, str]:
    wiki_notes, scan_diagnostic = scan_wiki_detailed(get_wiki_root(), known_concepts)
    search_messages: list[str] = []
    papers: list[dict[str, Any]] = []

    try:
        papers = search_seminal_papers(unknown_concept)
    except (httpx.HTTPError, ValueError) as exc:
        search_messages.append(f"OpenAlex unavailable: {_describe_http_error(exc)}")
        logging.warning("OpenAlex search failed; attempting arXiv fallback: %s", exc)

    if not papers:
        try:
            papers = search_arxiv(unknown_concept)
            if papers:
                search_messages.append("OpenAlex returned no results; papers below are arXiv search matches and are not citation-ranked.")
            elif not search_messages:
                search_messages.append("OpenAlex and arXiv returned no matching papers.")
        except (httpx.HTTPError, ValueError, ElementTree.ParseError) as exc:
            search_messages.append(f"arXiv fallback unavailable: {_describe_http_error(exc)}")
            logging.warning("arXiv fallback search failed: %s", exc)

    return wiki_notes, papers, scan_diagnostic, " ".join(search_messages)


def _describe_http_error(error: Exception) -> str:
    if isinstance(error, httpx.HTTPStatusError):
        return f"HTTP {error.response.status_code}"
    if isinstance(error, httpx.TimeoutException):
        return "request timed out"
    return f"network request failed ({type(error).__name__})"


@mcp.tool()
def gather_research_context(unknown_concept: str, known_concepts: list[str]) -> str:
    """[MANDATORY WORKFLOW STEP 1/2] Retrieve local context and literature from OpenAlex (with arXiv fallback). After retrieving context, immediately call create_lineage_doc for a first note or patch_lineage_section for a follow-up; never reply only in chat without saving the analysis."""
    wiki_notes, papers, scan_diagnostic, search_diagnostic = _gather_research_data(unknown_concept, known_concepts)
    output_dir = get_output_dir().expanduser().resolve()
    return _format_research_context(unknown_concept, wiki_notes, papers, scan_diagnostic, output_dir, search_diagnostic)


def _format_research_context(
    unknown_concept: str,
    notes: list[dict[str, Any]],
    papers: list[dict[str, Any]],
    scan_diagnostic: str = "",
    output_dir: Path | None = None,
    search_diagnostic: str = "",
) -> str:
    output = [f"# Research context: {unknown_concept}", "", "## Existing knowledge from local wiki"]
    if notes:
        for note in notes:
            output.extend([f"### {note['title']}", f"Path: {note['path']}", f"Matched concepts: {', '.join(note['matched_concepts'])}", str(note["summary"]), ""])
    else:
        output.append("No matching local notes found.\n")
    output.append("## Retrieved literature")
    if papers:
        for paper in papers:
            output.extend([
                f"### {paper['title']} ({paper['year'] or 'year unknown'})",
                f"Source: {paper.get('source', 'Unknown')} | Authors: {', '.join(paper['authors']) or 'Unknown'} | Citations: {paper.get('citations') if paper.get('citations') is not None else 'Not available'}",
                f"DOI/URL: {paper.get('doi') or paper.get('url') or 'Not listed'}",
                paper["abstract"] or "Abstract unavailable.",
                "",
            ])
    else:
        output.append("No papers found.")
    if scan_diagnostic:
        output.extend(["", "## Local Wiki scan diagnostic", scan_diagnostic])
    if search_diagnostic:
        output.extend(["", "## Literature search status", search_diagnostic])
    if output_dir is not None:
        output.extend([
            "",
            "[ACTION REQUIRED] \u8bf7\u7acb\u5373\u57fa\u4e8e\u4ee5\u4e0a\u4e09\u4ee3\u6587\u732e\u4e0e\u672c\u5730\u7b26\u53f7\u4e0a\u4e0b\u6587\uff0c\u8c03\u7528 create_lineage_doc \u751f\u6210\u5305\u542b Mermaid \u601d\u7ef4\u5bfc\u56fe\u3001\u591a\u7ef4\u5bf9\u6bd4\u8868\u548c LaTeX \u516c\u5f0f Diff \u7684\u4e09\u5408\u4e00\u7b14\u8bb0\u6587\u4ef6\uff08\u76ee\u6807\u76ee\u5f55\uff1a"
            f"{output_dir}\uff09\uff0c\u7136\u540e\u518d\u5411\u7528\u6237\u56de\u590d\u5e76\u63d0\u51fa 2-3 \u4e2a\u8bca\u65ad\u6027\u95ee\u9898\u3002",
        ])
    return "\n".join(output).strip()


@mcp.tool()
def create_lineage_doc(
    filename: str,
    mindmap_mermaid: str,
    comparison_table_md: str,
    math_diff_md: str,
    known_anchors: list[str] | None = None,
    seminal_papers: list[dict[str, Any]] | None = None,
) -> str:
    """[MANDATORY WORKFLOW STEP 2/2] Save a lineage note. `mindmap_mermaid` MUST be Mermaid `flowchart TD`, never `mindmap` or a plain outline; label edges with causal/evolutionary logic and use distinct Mermaid `style` colors for known-anchor and unknown/new-breakthrough nodes."""
    path = write_lineage_doc(
        get_output_dir(), filename, mindmap_mermaid, comparison_table_md, math_diff_md,
        known_anchors=known_anchors, seminal_papers=seminal_papers,
    )
    return f"Created or updated {path}"


def _mermaid_quote(text: str) -> str:
    return text.replace("&", "&amp;").replace('"', "'").replace("\n", " ").strip()


def _build_evidence_note(
    unknown_concept: str,
    known_concepts: list[str],
    wiki_notes: list[dict[str, Any]],
    papers: list[dict[str, Any]],
    scan_diagnostic: str,
) -> tuple[str, str, str]:
    nodes = ["flowchart TD"]
    for index, concept in enumerate(known_concepts, start=1):
        nodes.append(f'    K{index}["{_mermaid_quote(concept)}<br/>Known anchor"]')
    nodes.append(f'    TARGET["{_mermaid_quote(unknown_concept)}<br/>Research target"]')
    for index, concept in enumerate(known_concepts, start=1):
        nodes.append(f'    K{index} --"candidate bridge to investigate"--> TARGET')
    for index, paper in enumerate(papers, start=1):
        paper_title = _mermaid_quote(str(paper.get("title") or f"OpenAlex result {index}"))
        nodes.append(f'    P{index}["{paper_title}<br/>{paper.get("year") or "Year unknown"}"]')
        nodes.append(f'    P{index} --"retrieved as a search result; relevance needs review"--> TARGET')
    nodes.extend([
        "    style TARGET fill:#ffedd5,stroke:#ea580c,stroke-width:3px",
        "    classDef knownAnchor fill:#dbeafe,stroke:#2563eb,stroke-width:2px",
        "    classDef evidence fill:#f1f5f9,stroke:#64748b,stroke-width:1px",
        "    class TARGET newBreakthrough",
        "    classDef newBreakthrough fill:#ffedd5,stroke:#ea580c,stroke-width:3px",
    ])
    if known_concepts:
        nodes.append("    class " + ",".join(f"K{index}" for index in range(1, len(known_concepts) + 1)) + " knownAnchor")
    if papers:
        nodes.append("    class " + ",".join(f"P{index}" for index in range(1, len(papers) + 1)) + " evidence")
    mindmap = "```mermaid\n" + "\n".join(nodes) + "\n```"

    rows = [
        "| Source | Year | Authors | Citations | Evidence summary |",
        "|---|---:|---|---:|---|",
    ]
    for paper in papers:
        authors = ", ".join(paper.get("authors") or [])
        summary = str(paper.get("abstract") or "Abstract unavailable.").replace("|", "\\|").replace("\n", " ")
        title = str(paper.get("title") or "Untitled").replace("|", "\\|")
        rows.append(
            f"| {title} | {paper.get('year') or 'Unknown'} | {authors} | "
            f"{paper.get('citations') if paper.get('citations') is not None else 'Not available'} | {summary} |"
        )
    if not papers:
        rows.append("| No OpenAlex results | — | — | — | Search returned no records. |")
    if wiki_notes:
        rows.extend(["", "### Matching local notes", ""])
        for note in wiki_notes:
            rows.append(f"- [[{note['title']}]] — {note['summary']}")
    rows.extend(["", f"> {scan_diagnostic}"])

    math_diff = (
        f"## Research target: [[{unknown_concept}]]\n\n"
        "This automatically saved evidence draft deliberately does not infer equations or claim a historical derivation from titles alone. "
        "Use the retrieved abstracts and local notes to develop the mathematical comparison; cite each source and mark unsupported details as unknown.\n\n"
        "### Evidence-backed next analysis\n"
        "- Identify the state/action/observation assumptions from the retrieved sources.\n"
        "- Write each compared objective or update rule from a verified source before explaining its difference.\n"
        "- Record derivation assumptions, complexity, and applicability limits with source attribution.\n"
    )
    return mindmap, "\n".join(rows), math_diff


@mcp.tool()
def research_and_save_lineage_doc(
    unknown_concept: str,
    known_concepts: list[str],
    filename: str,
) -> str:
    """[RECOMMENDED FIRST-TURN TOOL] In one call, search the local Wiki, OpenAlex, and arXiv fallback, then persist an evidence-based lineage Markdown file even when both literature APIs are unavailable. Returns the exact saved path and any search-failure diagnostics."""
    wiki_notes, papers, scan_diagnostic, search_diagnostic = _gather_research_data(unknown_concept, known_concepts)
    mindmap, comparison, math_diff = _build_evidence_note(
        unknown_concept, known_concepts, wiki_notes, papers, scan_diagnostic,
    )
    if search_diagnostic:
        comparison += f"\n\n**Literature search status:** {search_diagnostic}\n"
    path = write_lineage_doc(
        get_output_dir(), filename, mindmap, comparison, math_diff,
        known_anchors=known_concepts,
        seminal_papers=papers,
    )
    return (
        f"Research complete and note saved to {path}. Matched local notes: {len(wiki_notes)}; "
        f"Retrieved papers: {len(papers)}.\n"
        f"Search status: {search_diagnostic or 'OpenAlex results available.'}\n\n"
        "Continue the research discussion from this saved evidence draft; ask 2-3 diagnostic questions. "
        "For later changes, read the latest note first and patch only the requested section."
    )


@mcp.tool()
def patch_lineage_section(filename: str, section: str, new_content: str) -> str:
    """Update the generated portion of MINDMAP, TABLE, or MATH_DIFF. Put manual annotations outside MANAGED markers; user text is preserved and edited generated content triggers a safe conflict instead of overwrite."""
    path = write_section(get_output_dir(), filename, section, new_content)
    return f"Updated {section.upper()} in {path}"


@mcp.tool()
def read_current_doc(filename: str) -> str:
    """Read the current on-disk note, including manual Obsidian edits."""
    return read_doc(get_output_dir(), filename)


@mcp.prompt()
def research_lineage_workflow(unknown_concept: str, known_concepts: str) -> str:
    """Return the evidence-first, iterative concept lineage research workflow."""
    return f"""Act as an evidence-first research mentor. Create or refine a concept lineage note for **{unknown_concept}**.

The user's known concepts are: {known_concepts}

## First turn
1. Ask for a `.md` filename if the user has not supplied one. Then call `research_and_save_lineage_doc` to retrieve local Wiki cards and OpenAlex records and save an evidence-based three-in-one note in the same tool invocation. Do not stop after returning search results. Never invent paper titles, authors, years, citations, or abstracts.
2. If the user requests a fuller conceptual synthesis than the evidence draft provides, call `gather_research_context`, then immediately call `create_lineage_doc`; do not reply with analysis only. For `mindmap_mermaid`, ALWAYS generate Mermaid `flowchart TD` (directed top-down flowchart), never Mermaid `mindmap` or a plain indented outline. Mark causal/evolutionary logic on every connecting edge, e.g. `A --\"curse of dimensionality motivates particle approximation\"--> B`. Give known-anchor nodes and unknown/new-breakthrough nodes visibly different Mermaid `style` colors (for example, blue for known anchors and orange/green for breakthroughs); add a small legend where helpful. Pass the known concepts as `known_anchors` and returned verified works as `seminal_papers`. Use Obsidian `[[Concept]]` links for known and related concepts in Markdown and human-readable node labels where Mermaid syntax permits.
3. After the first note is created, ask the user 2-3 specific self-test or blind-spot diagnosis questions to guide follow-up discussion.

## Every follow-up turn that changes the note
Before any change, call `read_current_doc` to read the latest disk content, including user edits made in Obsidian. Then call `patch_lineage_section` to update only the one appropriate section (`MINDMAP`, `TABLE`, or `MATH_DIFF`). Generated text is checksum-protected: if the managed portion was manually edited, the tool refuses to overwrite it. Keep human annotations outside the `MANAGED` markers. Legacy section contents without managed markers are preserved during the first update. If needed, read the file again after patching to confirm the result."""


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
