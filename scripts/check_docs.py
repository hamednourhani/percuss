#!/usr/bin/env python3
"""Zero-dependency documentation checker for Percuss.

Checks:
1. CLAUDE.md exists and is a symlink pointing to AGENTS.md.
2. Every relative Markdown link in README.md, AGENTS.md, and docs/**/*.md,
   and every link to this repository's main branch, points to an existing file/directory.
3. Every #anchor on a relative Markdown link resolves to a heading slug in
   the target Markdown file.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
REPO_MAIN_URL = "https://github.com/hamednourhani/percuss/blob/main/"

LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$")
FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")


def slugify_heading(text: str) -> str:
    """GitHub-style heading slug approximation."""
    # Strip inline markdown links [label](url) -> label
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    # Remove inline code backticks and basic emphasis markers
    text = text.replace("`", "").replace("*", "")
    text = text.strip().lower()
    # Keep word chars, spaces, hyphens; drop other punctuation
    text = re.sub(r"[^\w\s-]", "", text)
    # Convert each space to a hyphen (matches GitHub anchor generation, e.g. 'a & b' -> 'a--b')
    text = text.replace(" ", "-")
    return text.strip("-")


def strip_fenced_blocks(content: str) -> list[tuple[int, str]]:
    """Return (1-based line_no, line) tuples outside fenced code blocks."""
    result: list[tuple[int, str]] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    for idx, line in enumerate(content.splitlines(), start=1):
        m = FENCE_RE.match(line)
        if m:
            marker = m.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len:
                in_fence = False
            continue
        if not in_fence:
            result.append((idx, line))
    return result


def collect_headings(path: Path, cache: dict[Path, set[str]]) -> set[str]:
    if path in cache:
        return cache[path]
    slugs: set[str] = set()
    counts: dict[str, int] = {}
    content = path.read_text(encoding="utf-8")
    for _, line in strip_fenced_blocks(content):
        m = HEADING_RE.match(line)
        if not m:
            continue
        base = slugify_heading(m.group(1))
        if not base:
            continue
        count = counts.get(base, 0)
        counts[base] = count + 1
        slug = base if count == 0 else f"{base}-{count}"
        slugs.add(slug)
    cache[path] = slugs
    return slugs


def collect_doc_files() -> list[Path]:
    files: list[Path] = []
    for name in ("README.md", "AGENTS.md"):
        p = ROOT / name
        if p.exists():
            files.append(p)
    docs_dir = ROOT / "docs"
    if docs_dir.exists():
        files.extend(sorted(docs_dir.rglob("*.md")))
    return files


def check_claude_symlink(errors: list[str]) -> None:
    claude = ROOT / "CLAUDE.md"
    if not claude.exists() and not claude.is_symlink():
        errors.append("CLAUDE.md is missing (must be a symlink to AGENTS.md)")
        return
    if not claude.is_symlink():
        errors.append("CLAUDE.md must be a symlink to AGENTS.md, not a regular file")
        return
    target = claude.readlink()
    if str(target) != "AGENTS.md":
        errors.append(f"CLAUDE.md points to '{target}', expected 'AGENTS.md'")


def main() -> int:
    errors: list[str] = []
    check_claude_symlink(errors)

    doc_files = collect_doc_files()
    heading_cache: dict[Path, set[str]] = {}
    links_checked = 0

    for doc in doc_files:
        rel_doc = doc.relative_to(ROOT)
        content = doc.read_text(encoding="utf-8")
        for line_no, line in strip_fenced_blocks(content):
            # Ignore links inside inline code spans
            cleaned = re.sub(r"`[^`]*`", "", line)
            for match in LINK_RE.finditer(cleaned):
                raw_target = match.group(1).strip()
                if not raw_target:
                    continue
                if raw_target.startswith(REPO_MAIN_URL):
                    # Full links to this repo (used in README for PyPI) must exist too.
                    path_part = raw_target[len(REPO_MAIN_URL) :].split("#", 1)[0]
                    if not (ROOT / path_part).exists():
                        errors.append(f"{doc.relative_to(ROOT)}:{line_no}: broken link '{raw_target}'")
                    continue
                if raw_target.startswith(("http://", "https://", "mailto:", "file://")):
                    continue
                # Strip optional title part: path "title"
                raw_target = raw_target.split()[0]
                if raw_target.startswith("#"):
                    target_path = doc
                    anchor = unquote(raw_target[1:])
                else:
                    if "#" in raw_target:
                        path_part, anchor = raw_target.split("#", 1)
                        anchor = unquote(anchor)
                    else:
                        path_part, anchor = raw_target, ""
                    path_part = unquote(path_part)
                    target_path = (doc.parent / path_part).resolve()

                links_checked += 1

                if not target_path.exists():
                    errors.append(
                        f"{rel_doc}:{line_no}: broken link '{raw_target}' (missing {target_path.relative_to(ROOT) if target_path.is_relative_to(ROOT) else target_path})"
                    )
                    continue

                if anchor and target_path.is_file() and target_path.suffix == ".md":
                    headings = collect_headings(target_path, heading_cache)
                    if anchor.lower() not in headings:
                        errors.append(
                            f"{rel_doc}:{line_no}: missing anchor '#{anchor}' in {target_path.relative_to(ROOT)}"
                        )

    if errors:
        print(f"FAIL: {len(errors)} documentation error(s) found:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(
        f"OK: {len(doc_files)} docs checked, {links_checked} relative links verified, CLAUDE.md -> AGENTS.md OK."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
