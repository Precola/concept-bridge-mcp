from __future__ import annotations

import os
from pathlib import Path

import httpx
import pytest

from core.academic_api import search_seminal_papers
from core.config import get_output_dir, get_wiki_root
from core.doc_manager import create_lineage_doc, patch_lineage_section, read_current_doc
from core.wiki_scanner import scan_wiki, scan_wiki_detailed


def test_wiki_scanner_finds_keywords_and_wikilinks(tmp_path: Path) -> None:
    wiki = tmp_path / "wiki"
    wiki.mkdir()
    (wiki / "planning.md").write_text("# Planning\nMonte Carlo methods connect to [[POMDP]].\n", encoding="utf-8")

    notes = scan_wiki(wiki, ["POMDP"])

    assert len(notes) == 1
    assert notes[0]["title"] == "Planning"
    assert "POMDP" in notes[0]["matched_concepts"]


def test_missing_or_invalid_wiki_is_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import core.config

    monkeypatch.setattr(core.config, "_DOTENV_VALUES", {})
    monkeypatch.delenv("WIKI_ROOT_DIR", raising=False)
    monkeypatch.delenv("LOCAL_WIKI_DIR", raising=False)
    assert get_wiki_root() is None
    assert scan_wiki(get_wiki_root(), ["POMDP"]) == []

    monkeypatch.setenv("WIKI_ROOT_DIR", str(tmp_path / "does-not-exist"))
    assert get_wiki_root() is None
    assert scan_wiki(get_wiki_root(), ["POMDP"]) == []

    wiki = tmp_path / "configured-wiki"
    wiki.mkdir()
    (wiki / "pomdp.md").write_text("# POMDP\nPlanning under partial observability.", encoding="utf-8")
    monkeypatch.setenv("WIKI_ROOT_DIR", str(wiki))
    assert get_wiki_root() == wiki
    assert scan_wiki(get_wiki_root(), ["POMDP"])[0]["title"] == "POMDP"


def test_wiki_alias_expansion_and_scan_diagnostics(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import core.config

    monkeypatch.setattr(core.config, "_DOTENV_VALUES", {})
    wiki = tmp_path / "my wiki"
    wiki.mkdir()
    (wiki / "monte_carlo_planning.md").write_text("# Monte Carlo planning\nPlanning notes", encoding="utf-8")
    monkeypatch.delenv("WIKI_ROOT_DIR", raising=False)
    monkeypatch.setenv("LOCAL_WIKI_DIR", str(wiki))

    from core.config import get_wiki_root

    matches, diagnostic = scan_wiki_detailed(get_wiki_root(), ["monte-carlo planning"])
    _unmatched, unmatched_diagnostic = scan_wiki_detailed(get_wiki_root(), ["unmatched-term"])

    assert get_wiki_root() == wiki
    assert len(matches) == 1
    assert str(wiki) in diagnostic
    assert "\u5171\u53d1\u73b0 1 \u4e2a .md \u6587\u4ef6" in diagnostic
    assert "unmatched-term" in unmatched_diagnostic
    assert "\u5747\u672a\u547d\u4e2d" in unmatched_diagnostic


def test_nonempty_environment_alias_overrides_dotenv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import core.config

    dotenv_wiki = tmp_path / "dotenv-wiki"
    env_wiki = tmp_path / "env-wiki"
    dotenv_wiki.mkdir()
    env_wiki.mkdir()
    monkeypatch.setattr(core.config, "_DOTENV_VALUES", {"WIKI_ROOT_DIR": str(dotenv_wiki)})
    monkeypatch.delenv("WIKI_ROOT_DIR", raising=False)
    monkeypatch.setenv("LOCAL_WIKI_DIR", str(env_wiki))

    assert get_wiki_root() == env_wiki


def test_wiki_scan_diagnostic_reports_missing_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import core.config

    monkeypatch.setattr(core.config, "_DOTENV_VALUES", {})
    monkeypatch.delenv("WIKI_ROOT_DIR", raising=False)
    monkeypatch.delenv("LOCAL_WIKI_DIR", raising=False)

    matches, diagnostic = scan_wiki_detailed(None, ["POMDP"])

    assert matches == []
    assert "\u672a\u68c0\u6d4b\u5230\u6709\u6548\u7684 WIKI_ROOT_DIR" in diagnostic
    assert "\u672a\u914d\u7f6e" in diagnostic


def test_output_dir_defaults_to_project_workspace(monkeypatch: pytest.MonkeyPatch) -> None:
    import core.config

    monkeypatch.setattr(core.config, "_DOTENV_VALUES", {})
    monkeypatch.delenv("OUTPUT_DIR", raising=False)
    default = get_output_dir()
    assert default.is_absolute()
    assert "workspace" in default.parts
    assert "site-packages" not in str(default).casefold()


@pytest.mark.parametrize(
    ("system", "environment", "expected_parts"),
    [
        ("Windows", {"LOCALAPPDATA": r"C:\Users\Tester\AppData\Local"}, ("ConceptBridge", "workspace")),
        ("Darwin", {}, ("Library", "Application Support", "ConceptBridge", "workspace")),
        ("Linux", {"XDG_DATA_HOME": "/tmp/user-data"}, ("conceptbridge", "workspace")),
    ],
)
def test_default_output_dir_uses_os_user_data(
    tmp_path: Path,
    system: str,
    environment: dict[str, str],
    expected_parts: tuple[str, ...],
) -> None:
    from core.config import _default_output_dir

    result = _default_output_dir(system, environment, tmp_path)

    if system == "Linux":
        assert result.as_posix().startswith("/tmp/user-data/")
    else:
        assert result.is_absolute()
    assert result.parts[-len(expected_parts):] == expected_parts


def test_output_dir_environment_override_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import core.config

    monkeypatch.setattr(core.config, "_DOTENV_VALUES", {})
    monkeypatch.setenv("OUTPUT_DIR", str(tmp_path / "custom-output"))

    assert get_output_dir() == (tmp_path / "custom-output").resolve()


def test_generated_doc_has_obsidian_frontmatter_and_links(tmp_path: Path) -> None:
    path = create_lineage_doc(
        tmp_path, "pomdp-lineage.md", "flowchart TD\n A-->B", "| Method | Limit |", "\\(V(s)\\)",
        known_anchors=["Monte Carlo planning", "POMDP"],
        seminal_papers=[{"title": "Example work", "year": 2010}],
    )
    content = path.read_text(encoding="utf-8")

    assert content.startswith("---\n")
    assert 'title: "pomdp-lineage"' in content
    assert "created:" in content
    assert "tags: [concept-bridge, research-lineage]" in content
    assert 'known_anchors: ["Monte Carlo planning", "POMDP"]' in content
    assert 'seminal_papers: [{"title": "Example work", "year": 2010}]' in content
    assert "[[Monte Carlo planning]]" in content
    assert "[[POMDP]]" in content
    start = content.index("<!-- SECTION:MINDMAP -->")
    end = content.index("<!-- /SECTION:MINDMAP -->")
    mindmap_section = content[start:end]
    managed_start = mindmap_section.index("<!-- MANAGED:MINDMAP:START")
    managed_end = mindmap_section.index("<!-- MANAGED:MINDMAP:END -->")
    assert "\n\n```mermaid\n" in mindmap_section[managed_start:managed_end]
    assert "\n```\n\n" in mindmap_section[managed_start:managed_end]


@pytest.mark.parametrize("with_fence", [False, True])
def test_mindmap_patch_normalizes_mermaid_fence_outside_anchors(tmp_path: Path, with_fence: bool) -> None:
    path = create_lineage_doc(tmp_path, "lineage.md", "flowchart TD\n A-->B", "table", "math")
    new_content = 'flowchart TD\n    A --"causes"--> B'
    if with_fence:
        new_content = f"```mermaid\n{new_content}\n```"

    patch_lineage_section(tmp_path, "lineage.md", "MINDMAP", new_content)
    document = read_current_doc(tmp_path, "lineage.md")
    opening_marker = document.index("<!-- SECTION:MINDMAP -->")
    managed_start = document.index("<!-- MANAGED:MINDMAP:START", opening_marker)
    opening_fence = document.index("```mermaid", managed_start)
    closing_fence = document.index("```", opening_fence + len("```mermaid"))
    closing_marker = document.index("<!-- /SECTION:MINDMAP -->", closing_fence)

    assert opening_marker < opening_fence < closing_fence < closing_marker
    assert managed_start < opening_fence
    assert document[opening_marker:opening_fence].endswith("\n\n")
    assert document[closing_fence + 3:closing_marker].startswith("\n\n")
    assert document.count("```mermaid") == 1
    assert 'A --"causes"--> B' in document


def test_manual_edit_inside_managed_section_is_not_overwritten(tmp_path: Path) -> None:
    path = create_lineage_doc(tmp_path, "lineage.md", "flowchart TD\n A-->B", "table", "math")
    document = path.read_text(encoding="utf-8")
    document = document.replace("A-->B", "A --\"manual annotation\"--> B", 1)
    path.write_text(document, encoding="utf-8")

    with pytest.raises(ValueError, match="edited manually; refusing to overwrite"):
        patch_lineage_section(tmp_path, "lineage.md", "MINDMAP", "flowchart TD\n A-->C")

    assert path.read_text(encoding="utf-8") == document


def test_concurrent_file_edit_is_not_overwritten(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import core.doc_manager as doc_manager

    path = create_lineage_doc(tmp_path, "lineage.md", "flowchart TD\n A-->B", "table", "math")
    original_atomic_write = doc_manager._atomic_write

    def concurrent_edit(target: Path, content: str, expected_digest: str | None) -> None:
        target.write_text(target.read_text(encoding="utf-8") + "\nConcurrent user note\n", encoding="utf-8")
        original_atomic_write(target, content, expected_digest)

    monkeypatch.setattr(doc_manager, "_atomic_write", concurrent_edit)

    with pytest.raises(RuntimeError, match="changed on disk during this update"):
        patch_lineage_section(tmp_path, "lineage.md", "TABLE", "updated table")

    current = path.read_text(encoding="utf-8")
    assert "Concurrent user note" in current
    assert "updated table" not in current


def test_malformed_managed_markers_fail_without_writing(tmp_path: Path) -> None:
    path = create_lineage_doc(tmp_path, "lineage.md", "flowchart TD\n A-->B", "table", "math")
    document = path.read_text(encoding="utf-8").replace(
        "sha256=", "sha256=not-a-valid-digest-", 1,
    )
    path.write_text(document, encoding="utf-8")

    with pytest.raises(ValueError, match="managed markers are malformed"):
        patch_lineage_section(tmp_path, "lineage.md", "MINDMAP", "flowchart TD\n A-->C")

    assert path.read_text(encoding="utf-8") == document


def test_unmanaged_user_notes_inside_section_survive_patch(tmp_path: Path) -> None:
    path = create_lineage_doc(tmp_path, "lineage.md", "flowchart TD\n A-->B", "table", "math")
    document = path.read_text(encoding="utf-8")
    document = document.replace(
        "<!-- /SECTION:MINDMAP -->",
        "\nUser note: this link needs validation.\n\n<!-- /SECTION:MINDMAP -->",
        1,
    )
    path.write_text(document, encoding="utf-8")

    patch_lineage_section(tmp_path, "lineage.md", "MINDMAP", "flowchart TD\n A-->C")

    assert "User note: this link needs validation." in path.read_text(encoding="utf-8")


def test_legacy_section_is_preserved_on_first_managed_patch(tmp_path: Path) -> None:
    path = create_lineage_doc(tmp_path, "lineage.md", "flowchart TD\n A-->B", "table", "math")
    document = path.read_text(encoding="utf-8")
    begin = document.index("<!-- MANAGED:MINDMAP:START")
    finish = document.index("<!-- MANAGED:MINDMAP:END -->", begin) + len("<!-- MANAGED:MINDMAP:END -->")
    document = document[:begin] + document[finish:]
    document = document.replace("<!-- SECTION:MINDMAP -->", "<!-- SECTION:MINDMAP -->\n\nLegacy user comment and Mermaid graph\n", 1)
    path.write_text(document, encoding="utf-8")

    patch_lineage_section(tmp_path, "lineage.md", "MINDMAP", "flowchart TD\n A-->C")
    updated = path.read_text(encoding="utf-8")

    assert "Legacy user comment and Mermaid graph" in updated
    assert "flowchart TD\n A-->C" in updated
    assert updated.count("Legacy user comment and Mermaid graph") == 1
    assert "<!-- MANAGED:MINDMAP:START sha256=" in updated


def test_patch_preserves_manual_note_outside_target_section(tmp_path: Path) -> None:
    path = create_lineage_doc(tmp_path, "lineage.md", "flowchart TD\n A-->B", "| A | B |", "Initial equation")
    with path.open("a", encoding="utf-8") as note:
        note.write("\nUser annotation: revisit this connection.\n")

    patch_lineage_section(tmp_path, "lineage.md", "TABLE", "| Updated | Comparison |")
    current = read_current_doc(tmp_path, "lineage.md")

    assert "User annotation: revisit this connection." in current
    assert "| Updated | Comparison |" in current
    assert "Initial equation" in current


def test_repeated_patches_preserve_frontmatter_and_manual_sections(tmp_path: Path) -> None:
    path = create_lineage_doc(tmp_path, "lineage.md", "mindmap v1", "table v1", "math v1")
    current = path.read_text(encoding="utf-8")
    current = current.replace("table v1", "table v1\nUser highlight: keep this row", 1)
    current = current.replace("math v1", "math v1\nManual derivation note", 1)
    path.write_text(current, encoding="utf-8")

    patch_lineage_section(tmp_path, "lineage.md", "MINDMAP", "mindmap v2")
    patch_lineage_section(tmp_path, "lineage.md", "MINDMAP", "mindmap v3")
    current = read_current_doc(tmp_path, "lineage.md")

    assert "mindmap v3" in current
    assert "mindmap v2" not in current
    assert "User highlight: keep this row" in current
    assert "Manual derivation note" in current


def test_gather_context_runs_without_local_wiki(monkeypatch: pytest.MonkeyPatch) -> None:
    import core.config
    import mcp_server

    monkeypatch.setattr(core.config, "_DOTENV_VALUES", {})
    monkeypatch.delenv("WIKI_ROOT_DIR", raising=False)
    monkeypatch.delenv("LOCAL_WIKI_DIR", raising=False)
    monkeypatch.setattr(mcp_server, "search_seminal_papers", lambda query: [{
        "title": "Verified paper", "year": 2010, "citations": 5,
        "authors": ["Researcher"], "doi": None, "abstract": "Abstract.",
    }])

    result = mcp_server.gather_research_context("POMDP", ["Planning"])

    assert "No matching local notes found." in result
    assert "Verified paper (2010)" in result
    assert "[ACTION REQUIRED]" in result
    assert str(get_output_dir().resolve()) in result


def test_workflow_prompt_is_registered() -> None:
    import mcp_server

    prompt_names = {prompt.name for prompt in mcp_server.mcp._prompt_manager.list_prompts()}
    assert "research_lineage_workflow" in prompt_names


def test_mindmap_workflow_requires_causal_styled_flowchart() -> None:
    import mcp_server
    from core.doc_manager import create_lineage_doc as write_note

    prompt_text = mcp_server.research_lineage_workflow("new concept", "known concept")
    assert "ALWAYS generate Mermaid `flowchart TD`" in prompt_text
    assert "causal/evolutionary logic on every connecting edge" in prompt_text
    assert "visibly different Mermaid `style` colors" in prompt_text
    assert "flowchart TD" in write_note.__doc__


def test_one_call_research_tool_saves_note(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import mcp_server

    monkeypatch.setattr(mcp_server, "get_output_dir", lambda: tmp_path)
    monkeypatch.setattr(mcp_server, "_gather_research_data", lambda concept, known: (
        [{"title": "Known card", "summary": "Local evidence", "path": str(tmp_path / "known.md")}],
        [{"title": "Verified work", "year": 2024, "authors": ["A. Author"], "citations": 7,
          "abstract": "Paper abstract", "doi": "https://doi.org/example"}],
        "Scanned fixture Wiki.",
        "",
    ))

    result = mcp_server.research_and_save_lineage_doc("New concept", ["Known concept"], "new-concept.md")

    note = tmp_path / "new-concept.md"
    content = note.read_text(encoding="utf-8")
    assert "saved to" in result
    assert "Verified work" in content
    assert "[[Known concept]]" in content
    assert "flowchart TD" in content
    assert "| Source | Year | Authors | Citations | Evidence summary |" in content


def test_search_falls_back_to_arxiv_when_openalex_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    import mcp_server

    def fail_openalex(query: str) -> list[dict[str, object]]:
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(mcp_server, "get_wiki_root", lambda: None)
    monkeypatch.setattr(mcp_server, "scan_wiki_detailed", lambda root, concepts: ([], "No local Wiki."))
    monkeypatch.setattr(mcp_server, "search_seminal_papers", fail_openalex)
    monkeypatch.setattr(mcp_server, "search_arxiv", lambda query: [{
        "title": "arXiv result", "year": 2022, "authors": ["A. Researcher"],
        "citations": None, "abstract": "arXiv abstract", "doi": None,
        "url": "https://arxiv.org/abs/example", "source": "arXiv",
    }])

    wiki, papers, _wiki_status, literature_status = mcp_server._gather_research_data("test topic", [])

    assert wiki == []
    assert papers[0]["source"] == "arXiv"
    assert "OpenAlex unavailable" in literature_status


def test_one_call_saves_local_context_when_literature_apis_are_down(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import mcp_server

    monkeypatch.setattr(mcp_server, "get_output_dir", lambda: tmp_path)
    monkeypatch.setattr(mcp_server, "_gather_research_data", lambda concept, known: (
        [{"title": "Local concept note", "summary": "Useful local context", "path": "local.md"}],
        [],
        "Scanned 1 local note.",
        "OpenAlex unavailable: request timed out. arXiv fallback unavailable: request timed out.",
    ))

    result = mcp_server.research_and_save_lineage_doc("New concept", ["Known concept"], "offline.md")
    saved_note = (tmp_path / "offline.md").read_text(encoding="utf-8")

    assert "note saved to" in result
    assert "OpenAlex unavailable" in result
    assert "Local concept note" in saved_note
    assert "Literature search status" in saved_note
    assert "arXiv fallback unavailable" in saved_note


def test_one_call_tool_is_registered() -> None:
    import mcp_server

    tool_names = {tool.name for tool in mcp_server.mcp._tool_manager.list_tools()}
    assert "research_and_save_lineage_doc" in tool_names


def test_one_call_workflow_saves_through_mcp_protocol(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    import mcp_server
    from mcp.shared.memory import create_connected_server_and_client_session

    monkeypatch.setattr(mcp_server, "get_output_dir", lambda: tmp_path)
    monkeypatch.setattr(mcp_server, "_gather_research_data", lambda concept, known: (
        [],
        [{"title": "Protocol verified source", "year": 2025, "authors": ["R. Scholar"],
          "citations": 3, "abstract": "Verified test abstract.", "doi": None}],
        "Test Wiki scan.",
        "",
    ))

    async def exercise_client() -> str:
        async with create_connected_server_and_client_session(mcp_server.mcp) as client:
            await client.initialize()
            tool_list = await client.list_tools()
            assert "research_and_save_lineage_doc" in {tool.name for tool in tool_list.tools}
            result = await client.call_tool("research_and_save_lineage_doc", {
                "unknown_concept": "Protocol concept",
                "known_concepts": ["Known anchor"],
                "filename": "protocol-concept.md",
            })
            return " ".join(content.text for content in result.content if hasattr(content, "text"))

    result_text = asyncio.run(exercise_client())

    assert "note saved to" in result_text
    saved_note = (tmp_path / "protocol-concept.md").read_text(encoding="utf-8")
    assert "Protocol verified source" in saved_note
    assert "[[Known anchor]]" in saved_note


def test_seminal_papers_live_openalex() -> None:
    if os.getenv("CONCEPTBRIDGE_SKIP_LIVE_TESTS") == "1":
        pytest.skip("live OpenAlex verification disabled")
    try:
        papers = search_seminal_papers("Monte Carlo Planning in POMDPs", limit=25)
    except httpx.RequestError as exc:
        pytest.skip(f"OpenAlex is unreachable from this environment: {exc}")
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 429:
            pytest.skip("OpenAlex rate-limited this live verification request")
        raise
    assert papers
    assert any(
        "Monte-Carlo Planning in Large POMDPs" in (paper["title"] or "")
        and paper["year"] == 2010
        and any("Silver" in author for author in paper["authors"])
        for paper in papers
    ), papers
