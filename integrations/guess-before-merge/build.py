"""把Skill和引擎打成一个能直接上传的文件夹和zip。

用法：python build.py [输出目录]，默认是旁边的dist，不进仓库。
"""
import hashlib
import json
import re
import shutil
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAME = "guess-before-merge"
OWN = ["SKILL.md", "skill_display.md", "NOTICE", "scripts/guess.py", "references/output.md", "references/example.py"]
UNUSED = {"cli.py", "__main__.py"}  # Skill有自己的入口，自带的示例函数库也用不着


def build(parent: Path, engine: Path = HERE.parents[1] / "packages/mindiff") -> Path:
    target = parent / NAME
    if target.exists():
        if not (target / "scripts/engine/SOURCE.json").is_file():
            raise SystemExit(f"{target}已经存在，而且不是打包生成的，没有动它。请换一个输出目录。")
        shutil.rmtree(target)
    files = {name: HERE / name for name in OWN}
    files["LICENSE"] = engine / "LICENSE"
    files["scripts/engine/LICENSE"] = engine / "LICENSE"
    code = [p for p in sorted((engine / "src/mindiff").glob("*.py")) if p.name not in UNUSED]
    files.update({f"scripts/engine/mindiff/{p.name}": p for p in code})
    for name, source in files.items():
        path = target / name  # 换行统一成\n，在哪台机器上打包都一样
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(source.read_bytes().replace(b"\r\n", b"\n"))
    version = re.search(r'^version = "(.+)"', (engine / "pyproject.toml").read_text(encoding="utf-8"), re.M).group(1)
    digest = hashlib.sha256(b"".join((target / f"scripts/engine/mindiff/{p.name}").read_bytes() for p in code)).hexdigest()
    note = json.dumps({"name": "mindiff", "version": version, "sha256": digest}, indent=2) + "\n"
    (target / "scripts/engine/SOURCE.json").write_text(note, encoding="utf-8", newline="\n")
    with zipfile.ZipFile(parent / f"{NAME}.zip", "w", zipfile.ZIP_DEFLATED) as package:
        for path in sorted(p for p in target.rglob("*") if p.is_file()):
            entry = zipfile.ZipInfo(path.relative_to(parent).as_posix(), (2026, 1, 1, 0, 0, 0))  # 时间写死，内容没变打出来的包就一样
            entry.external_attr = 0o644 << 16
            package.writestr(entry, path.read_bytes(), zipfile.ZIP_DEFLATED)
    return target


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    folder = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else HERE / "dist"
    folder.mkdir(parents=True, exist_ok=True)
    made = build(folder)
    size = (folder / f"{NAME}.zip").stat().st_size // 1024
    print(f"打好了：{made}\n压缩包：{folder / (NAME + '.zip')}（{size}KB）")
