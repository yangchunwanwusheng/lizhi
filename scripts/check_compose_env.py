"""查STUDIO_开头的变量有没有漏写。只用标准库，在仓库根运行：

    python scripts/check_compose_env.py

代码里读到的变量要写在两处：docker-compose.yml里读它的那个容器的environment（漏了的话，在.env里改了不生效也不报错），
和.env.example（漏了的话，用的人不知道有这个开关）。
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# 容器 -> 它跑的代码。scripts/studio.py是不用Docker时的入口，端口那几个变量容器里用不到
SERVICES = {"api": "backend/proofpilot", "jiuwen": "services/jiuwen"}
SKIP = {".venv", "tests", "__pycache__"}
NAME = re.compile(r"""["'](STUDIO_[A-Z0-9_]+)["']""")
FALLBACK = re.compile(r"""getenv\(\s*["'](STUDIO_[A-Z0-9_]+)["']\s*,\s*["']([^"']+)["']""")


def passed(compose, service):
    """service的environment里写了哪些变量，各自的写法是什么。"""
    block = re.search(rf"^  {service}:\n(.*?)(?=^  \S|^\S|\Z)", compose, re.M | re.S)
    env = block and re.search(r"^    environment:\n((?:      .*\n|\s*\n)+)", block.group(1), re.M)
    if not env:
        raise SystemExit(f"docker-compose.yml里找不到{service}的environment")
    return dict(re.findall(r"^      ([A-Z0-9_]+):[ \t]*(.*)$", env.group(1), re.M))


def read(folder):
    """这个目录的代码读哪些变量、在哪读，以及代码里给了非空默认值的那些。"""
    names, fallbacks = {}, {}
    for path in sorted((ROOT / folder).rglob("*.py")):
        if SKIP & set(path.relative_to(ROOT / folder).parts):
            continue
        for number, line in enumerate(path.read_text("utf-8").splitlines(), 1):
            for name in NAME.findall(line):
                names.setdefault(name, f"{path.relative_to(ROOT).as_posix()}:{number}")
            fallbacks.update(FALLBACK.findall(line))
    return names, fallbacks


def problems(compose, example):
    found, listed = [], set(re.findall(r"^(STUDIO_[A-Z0-9_]+)=", example, re.M))
    for service, folder in SERVICES.items():
        env, (names, fallbacks) = passed(compose, service), read(folder)
        for name in sorted(names):
            if name not in listed:
                found.append(f".env.example里没有{name}（{names[name]}在读）")
            if name not in env:
                found.append(f"{service}没有传{name}（{names[name]}在读）")
            # 写成${X:-}时容器里拿到的是空串，会盖掉代码里的默认值
            elif name in fallbacks and env[name] == "${" + name + ":-}":
                found.append(f"{service}传{name}时默认是空串，代码里的默认值是{fallbacks[name]}")
        found += [f"{service}传了{name}，但它的代码里没有读" for name in sorted(env) if name.startswith("STUDIO_") and name not in names]
    return found


if __name__ == "__main__":
    lines = problems(*((ROOT / name).read_text("utf-8") for name in ("docker-compose.yml", ".env.example")))
    print("\n".join(lines) or "docker-compose.yml和.env.example里的STUDIO_变量齐全")
    sys.exit(1 if lines else 0)
