# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Check local links and ownership notices in the user-facing guides."""

from pathlib import Path
import re
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[1]
COPYRIGHT = "Copyright (c) 2026 Xiao Pan. All rights reserved."
LINK = re.compile(r"\]\((<[^>]+>|[^()\s]+)\)")


def documents() -> list[Path]:
    roots = ("assets", "data", "docs", "examples", "references")
    return sorted({*ROOT.glob("*.md"), *(path for directory in roots for path in (ROOT / directory).rglob("*.md"))})


def check() -> int:
    paths = documents()
    errors = []
    for path in paths:
        name = path.relative_to(ROOT)
        content = path.read_text(encoding="utf-8")
        if not content.rstrip().endswith(COPYRIGHT):
            errors.append(f"{name}: missing ownership notice")
        for target in LINK.findall(content):
            if target.lstrip("<").startswith(("https://", "http://", "mailto:")):
                continue
            url = urlsplit(target.strip("<>"))
            source = (path.parent / unquote(url.path)).resolve() if url.path else path
            if (url.scheme or url.netloc or not source.is_relative_to(ROOT) or not source.exists()):
                errors.append(f"{name}: invalid local link {target}")
            elif match := re.fullmatch(r"L([1-9][0-9]*)", url.fragment):
                if int(match[1]) > len(source.read_text(encoding="utf-8").splitlines()):
                    errors.append(f"{name}: source line out of range {target}")
    if errors:
        raise ValueError("\n".join(errors))
    return len(paths)


if __name__ == "__main__":
    try:
        count = check()
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    print(f"Checked {count} Markdown documents")
