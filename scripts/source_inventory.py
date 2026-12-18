"""列出交付树中的来源核对范围，可选与本地上游归档做逐字片段比对。仅作线索，不计算原创率。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import tarfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXTENSIONS = {
    ".py",
    ".ts",
    ".vue",
    ".js",
    ".mjs",
    ".cjs",
    ".css",
    ".html",
    ".ps1",
    ".sh",
    ".sql",
}
PUBLIC_EXTERNAL = {
    "frontend/public/interviewer/headworklet.js": "HeadAudio · MIT",
    "frontend/public/interviewer/visemes.bin": "HeadAudio · MIT",
}
ATTRIBUTED = {
    "backend/proofpilot/core/datetime.py": "Yuxi · MIT",
    "backend/proofpilot/core/errors.py": "Yuxi · MIT",
}
SKIP = {
    ".git",
    "node_modules",
    ".venv",
    "__pycache__",
    "dist",
    "data",
    "logs",
    ".pytest_cache",
    ".ruff_cache",
}


def paths():
    # 与待交付树保持一致，包含本地未暂存源码；解压后的干净源码包也可以独立核对。
    if (ROOT / ".git").exists():
        raw = subprocess.check_output(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            cwd=ROOT,
        )
        found = {ROOT / name for name in raw.decode().split("\0") if name}
    else:
        found = set()
        for directory, folders, files in os.walk(ROOT):
            folders[:] = [d for d in folders if d not in SKIP]
            found.update(Path(directory) / name for name in files)
    for path in sorted(found):
        if (
            path.is_file()
            and path.suffix.lower() in EXTENSIONS
            and not path.is_symlink()
        ):
            name = path.relative_to(ROOT)
            if not (SKIP & set(name.parts)):
                yield name.as_posix(), path


def windows(source):
    lines = []
    for no, line in enumerate(source.splitlines(), 1):
        value = re.sub(r"\s+", "", line)
        if value and not value.startswith(("#", "//", "<!--", "/*", "*")):
            lines.append((no, value))
    for start in range(len(lines) - 11):
        text = "\n".join(s for _, s in lines[start : start + 12]).encode()
        if len(text) >= 220:
            yield hashlib.sha256(text).digest(), lines[start][0], lines[start + 11][0]


def scope(name):
    if name in PUBLIC_EXTERNAL:
        return "vendored"
    if "tests" in name.split("/") or name.startswith(("benchmarks/", "corpus/")):
        return "verification"
    if name.startswith(
        ("backend/proofpilot/", "frontend/src/", "frontend/public/", "services/jiuwen/")
    ):
        return "application"
    return "tools"


def inventory(reference=None):
    results = []
    counts = Counter()
    by_hash = {}
    for name, src in paths():
        data = src.read_bytes()
        lines = sum(bool(line.strip()) for line in data.splitlines())
        group = scope(name)
        counts[group] += lines
        results.append(
            {
                "file": name,
                "scope": group,
                "nonblank": lines,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        )
        if reference and group == "application":
            for digest, start, end in windows(data.decode("utf-8-sig")):
                by_hash.setdefault(digest, []).append((name, start, end))
    audit = {
        "files": results,
        "nonblank": dict(counts),
        "attributed_utilities": ATTRIBUTED,
        "external_files": PUBLIC_EXTERNAL,
        "limits": "Nonblank physical lines include comments. Minified assets, installed packages, models, provenance of ideas and rewritten code require separate review. This is not a contest compliance decision.",
    }
    if reference:
        matches = []
        checked = 0
        with tarfile.open(reference) as archive:
            revision = archive.pax_headers.get("comment")
            for item in archive:
                path = Path(item.name)
                if (
                    not item.isfile()
                    or path.suffix.lower() not in EXTENSIONS
                    or SKIP & set(path.parts)
                ):
                    continue
                if item.size > 5_000_000:
                    continue
                with archive.extractfile(item) as source:
                    raw = source.read()
                checked += 1
                for digest, start, end in windows(
                    raw.decode("utf-8-sig", errors="replace")
                ):
                    for name, lo, hi in by_hash.get(digest, []):
                        matches.append(
                            {
                                "local": name,
                                "lines": [lo, hi],
                                "reference": item.name,
                                "source_lines": [start, end],
                            }
                        )
        audit["reference"] = {
            "revision": revision,
            "checked": checked,
            "line_window": 12,
            "min_bytes": 220,
            "matches": matches,
        }
    return audit


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference-tar", type=Path)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    result = inventory(args.reference_tar)
    if args.json:
        args.json.write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    print(
        json.dumps(
            {
                "files": len(result["files"]),
                "nonblank": result["nonblank"],
                "reference_files": result.get("reference", {}).get("checked"),
                "matched_windows": len(result["reference"]["matches"])
                if args.reference_tar
                else None,
            },
            ensure_ascii=False,
        )
    )
