"""Check every relative link and image in the given Markdown files, the way
GitHub resolves them: the target must exist, must not be ignored by git, and a
#fragment must match a heading in the target file (GitHub's slug rules).
External links are listed, not fetched.

    python -m scripts.check_doc_links README.md docs/model-card.md   (from the repository root)
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

LINK = re.compile(r"!?\[(?:[^\]\[]|\[[^\]]*\])*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
HEADING = re.compile(r"^#{1,6}\s+(.*?)\s*#*\s*$", re.M)
FENCE = re.compile(r"^```.*?^```", re.M | re.S)


def slug(heading: str) -> str:
    """GitHub's anchor for a heading: lowercase, markup and punctuation
    dropped (hyphens and underscores kept), spaces to hyphens."""
    text = re.sub(r"[`*_]|\[([^\]]*)\]\([^)]*\)", r"\1", heading).strip().lower()
    return re.sub(r"[^\w\- ]", "", text).replace(" ", "-")


def anchors(path: Path) -> set[str]:
    seen: dict[str, int] = {}
    out = set()
    for h in HEADING.findall(FENCE.sub("", path.read_text(encoding="utf-8"))):
        s = slug(h)
        n = seen.get(s, 0)
        out.add(s if n == 0 else f"{s}-{n}")
        seen[s] = n + 1
    return out


def ignored(path: Path) -> bool:
    return subprocess.run(["git", "check-ignore", "-q", str(path)]).returncode == 0


def check(md: Path) -> tuple[list[str], list[str], int]:
    problems, external, count = [], [], 0
    for target in LINK.findall(FENCE.sub("", md.read_text(encoding="utf-8"))):
        count += 1
        if re.match(r"[a-z]+:", target):
            external.append(target)
            continue
        file_part, _, fragment = target.partition("#")
        dest = (md.parent / file_part).resolve() if file_part else md.resolve()
        if not dest.exists():
            problems.append(f"{md}: {target} -- no such file")
            continue
        if ignored(dest):
            problems.append(f"{md}: {target} -- ignored by git, so missing on GitHub")
        if fragment and dest.is_file() and fragment not in anchors(dest):
            problems.append(f"{md}: {target} -- no heading with that anchor")
    return problems, external, count


def main(files: list[str]) -> int:
    failed = False
    for name in files:
        problems, external, count = check(Path(name))
        print(f"{name}: {count} links, {count - len(external)} relative, {len(problems)} problems")
        for e in external:
            print(f"  external, not fetched: {e}")
        for p in problems:
            print(f"  PROBLEM {p}")
        failed |= bool(problems)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
