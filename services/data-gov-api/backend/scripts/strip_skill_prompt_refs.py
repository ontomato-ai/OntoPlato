"""Remove legacy ``prompt_refs`` frontmatter without rewriting Skill bodies.

The first migration pass removed the ``prompt_refs:`` key with a regular
expression that could consume the indentation of the first list item.  That
left an invalid top-level ``- item`` in the YAML frontmatter.  The cleanup is
line based so it handles both the original shape and already-damaged files,
while limiting removals to the frontmatter block.
"""

from __future__ import annotations

import re
from pathlib import Path


BACKEND_ROOT = Path(__file__).resolve().parents[1]
_ORPHAN_PROMPT_ITEM = re.compile(
    r"^  - (?:prompts/|references/|mapping_rule_|ai_schema_recognition\.method)"
)


def _strip_prompt_refs_text(text: str) -> str:
    """Remove prompt reference metadata and orphaned list items from YAML."""

    lines = text.splitlines(keepends=True)
    if not lines or lines[0].lstrip("\ufeff").strip() != "---":
        return text

    in_frontmatter = True
    skip_prompt_items = False
    skip_orphan_prompt_items = False
    kept: list[str] = []
    for index, line in enumerate(lines):
        raw = line.rstrip("\r\n")
        if index == 0:
            kept.append(line)
            continue
        if in_frontmatter and raw.strip() == "---":
            in_frontmatter = False
            skip_prompt_items = False
            skip_orphan_prompt_items = False
            kept.append(line)
            continue

        if in_frontmatter:
            if raw.strip().startswith("prompt_refs:") and not raw[:1].isspace():
                skip_prompt_items = True
                continue
            if skip_prompt_items:
                # The old regex could leave the first item unindented.  A
                # continuation is either indented or a bare list item.
                if raw[:1].isspace() or raw.startswith("-") or not raw.strip():
                    continue
                skip_prompt_items = False
            if skip_orphan_prompt_items:
                if raw.startswith("  -") or not raw.strip():
                    continue
                skip_orphan_prompt_items = False
            if _ORPHAN_PROMPT_ITEM.match(raw):
                skip_orphan_prompt_items = True
                continue
            # A bare list item cannot be valid inside the mapping-shaped
            # Skill frontmatter.  It is the signature of the old cleanup bug.
            if raw.startswith("-"):
                skip_prompt_items = True
                continue
        kept.append(line)

    return "".join(kept)


def strip_prompt_refs(skills_root: Path = BACKEND_ROOT / "skills") -> int:
    changed = 0
    for path in sorted(Path(skills_root).glob("*/SKILL.md")):
        original = path.read_bytes()
        has_bom = original.startswith(b"\xef\xbb\xbf")
        decoded = original.decode("utf-8-sig")
        updated_text = _strip_prompt_refs_text(decoded)
        updated = (b"\xef\xbb\xbf" if has_bom else b"") + updated_text.encode("utf-8")
        if updated != original:
            path.write_bytes(updated)
            changed += 1
    return changed


if __name__ == "__main__":
    print(strip_prompt_refs())
