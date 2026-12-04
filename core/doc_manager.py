"""Manage a single Markdown document with isolated, user-editable sections."""

from __future__ import annotations

import json
import hashlib
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from core.config import get_output_dir


SECTION_NAMES = ("MINDMAP", "TABLE", "MATH_DIFF")
SECTION_PATTERN = re.compile(
    r"(?P<start><!-- SECTION:(?P<name>MINDMAP|TABLE|MATH_DIFF) -->)"
    r"(?P<body>.*?)"
    r"(?P<end><!-- /SECTION:(?P=name) -->)",
    re.DOTALL,
)
MANAGED_PATTERN = re.compile(
    r"(?P<start><!-- MANAGED:(?P<name>MINDMAP|TABLE|MATH_DIFF):START sha256=(?P<digest>[0-9a-f]{64}) -->)"
    r"(?P<body>.*?)"
    r"(?P<end><!-- MANAGED:(?P=name):END -->)",
    re.DOTALL,
)
TEMPLATES = {
    "MINDMAP": "## Concept evolution flowchart\n\n",
    "TABLE": "## Multidimensional comparison\n\n",
    "MATH_DIFF": "## Historical motivation and mathematical diff\n\n",
}


def _resolve_doc(workspace_dir: str | Path, filename: str) -> Path:
    if not filename or Path(filename).name != filename or filename in {".", ".."}:
        raise ValueError("filename must be a simple file name, not a path")
    if Path(filename).suffix.lower() != ".md":
        raise ValueError("filename must end in .md")
    root = Path(workspace_dir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    target = (root / filename).resolve()
    if target.parent != root:
        raise ValueError("document must be stored directly in WORKSPACE_DIR")
    return target


def _section_markers(section: str) -> tuple[str, str]:
    normalized = section.upper()
    if normalized not in SECTION_NAMES:
        raise ValueError(f"section must be one of: {', '.join(SECTION_NAMES)}")
    return f"<!-- SECTION:{normalized} -->", f"<!-- /SECTION:{normalized} -->"


def _format_section_content(section: str, content: str) -> str:
    """Normalize Mermaid fences inside a section body, keeping markers outside them."""
    normalized = content.strip()
    if section.upper() != "MINDMAP":
        return normalized

    lines = normalized.splitlines()
    if lines and re.fullmatch(r"```(?:mermaid)?\s*", lines[0], re.IGNORECASE):
        lines = lines[1:]
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    mermaid = "\n".join(lines).strip()
    return f"```mermaid\n{mermaid}\n```"


def _managed_block(section: str, content: str) -> str:
    formatted = _format_section_content(section, content)
    payload = f"\n\n{formatted}\n\n" if section.upper() == "MINDMAP" else f"\n{formatted}\n"
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return (
        f"<!-- MANAGED:{section.upper()}:START sha256={digest} -->"
        f"{payload}"
        f"<!-- MANAGED:{section.upper()}:END -->"
    )


def _replace_section(document: str, section: str, content: str) -> str:
    start_marker, end_marker = _section_markers(section)
    if document.count(start_marker) != 1 or document.count(end_marker) != 1:
        raise ValueError(f"document must contain exactly one matching pair of {section.upper()} markers")
    matches = [match for match in SECTION_PATTERN.finditer(document) if match.group("name") == section.upper()]
    if len(matches) != 1:
        raise ValueError(f"document must contain exactly one {section.upper()} section; found {len(matches)}")
    match = matches[0]
    existing_body = document[match.start("body"):match.end("body")]
    managed = [item for item in MANAGED_PATTERN.finditer(existing_body) if item.group("name") == section.upper()]
    start_marker = f"<!-- MANAGED:{section.upper()}:START"
    end_marker = f"<!-- MANAGED:{section.upper()}:END -->"
    if (
        existing_body.count(start_marker) != existing_body.count(end_marker)
        or len(managed) > 1
        or (existing_body.count(start_marker) > 0 and not managed)
    ):
        raise ValueError(f"{section.upper()} managed markers are malformed; no changes were written")

    replacement = _managed_block(section, content)
    if managed:
        current = managed[0].group("body")
        actual_digest = hashlib.sha256(current.encode("utf-8")).hexdigest()
        if actual_digest != managed[0].group("digest"):
            raise ValueError(
                f"The managed {section.upper()} content was edited manually; refusing to overwrite it. "
                "Move those edits outside the MANAGED markers, or restore the generated block before retrying."
            )
        new_body = existing_body[:managed[0].start()] + replacement + existing_body[managed[0].end():]
    else:
        # Legacy sections have no safe boundary between generated text and user edits.
        # Preserve their complete contents and append a new managed region.
        preserved = existing_body.rstrip()
        if preserved:
            separator = "\n\n"
            new_body = preserved + separator + replacement + "\n"
        else:
            new_body = "\n" + replacement + "\n"

    return document[:match.start("body")] + new_body + document[match.end("body"):]


def _file_digest(path: Path) -> str | None:
    if not path.exists():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _atomic_write(path: Path, content: str, expected_digest: str | None) -> None:
    fd, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if _file_digest(path) != expected_digest:
            raise RuntimeError(
                f"{path.name} changed on disk during this update; no changes were written. "
                "Read the latest file and retry to avoid losing edits."
            )
        os.replace(temporary_name, path)
    except Exception:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise


def create_lineage_doc(
    workspace_dir: str | Path | None,
    filename: str,
    mindmap_mermaid: str,
    comparison_table_md: str,
    math_diff_md: str,
    known_anchors: list[str] | None = None,
    seminal_papers: list[dict[str, object]] | None = None,
) -> Path:
    """Create a lineage note with a Mermaid flowchart TD concept map, causal edge labels and distinct known-anchor/new-breakthrough styles. Generated text is checksum-protected inside MANAGED markers; user annotations belong outside those markers and are retained on section updates."""
    path = _resolve_doc(workspace_dir or get_output_dir(), filename)
    expected_digest = _file_digest(path)
    incoming = {"MINDMAP": mindmap_mermaid, "TABLE": comparison_table_md, "MATH_DIFF": math_diff_md}
    if path.exists():
        document = path.read_text(encoding="utf-8")
        for section, content in incoming.items():
            document = _replace_section(document, section, content)
    else:
        anchors = list(dict.fromkeys(anchor.strip() for anchor in (known_anchors or []) if anchor.strip()))
        papers = seminal_papers or []
        sections = []
        for section, content in incoming.items():
            managed = _managed_block(section, content)
            sections.append(f"{TEMPLATES[section]}\n<!-- SECTION:{section} -->\n{managed}\n<!-- /SECTION:{section} -->")
        linked_anchors = "\n".join(f"- [[{anchor}]]" for anchor in anchors) or "- No known concepts provided yet."
        document = (
            "---\n"
            f"title: {json.dumps(Path(filename).stem, ensure_ascii=False)}\n"
            f"created: {datetime.now(timezone.utc).isoformat(timespec='seconds')}\n"
            "tags: [concept-bridge, research-lineage]\n"
            f"known_anchors: {json.dumps(anchors, ensure_ascii=False)}\n"
            f"seminal_papers: {json.dumps(papers, ensure_ascii=False)}\n"
            "---\n\n"
            "## Linked concepts\n\n"
            f"{linked_anchors}\n\n"
            + "\n\n".join(sections)
            + "\n"
        )
    _atomic_write(path, document, expected_digest)
    return path


def patch_lineage_section(workspace_dir: str | Path | None, filename: str, section: str, new_content: str) -> Path:
    """Patch the generated portion of a section after reading disk; preserve user content outside MANAGED markers and refuse checksum conflicts."""
    path = _resolve_doc(workspace_dir or get_output_dir(), filename)
    if not path.exists():
        raise FileNotFoundError(f"lineage document does not exist: {path}")
    expected_digest = _file_digest(path)
    latest_document = path.read_text(encoding="utf-8")
    updated_document = _replace_section(latest_document, section, new_content)
    _atomic_write(path, updated_document, expected_digest)
    return path


def read_current_doc(workspace_dir: str | Path | None, filename: str) -> str:
    """Read a note exactly as it currently exists on disk."""
    return _resolve_doc(workspace_dir or get_output_dir(), filename).read_text(encoding="utf-8")
