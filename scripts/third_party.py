"""从锁文件和已安装的包里生成第三方依赖声明，写到docs/third_party.md。

在仓库根目录跑，三套环境装好以后（启动过一次就有）：

    backend/.venv/bin/python scripts/third_party.py            # Windows用backend\\.venv\\Scripts\\python.exe
    backend/.venv/bin/python scripts/third_party.py --check    # 只比对，不改文件，对不上就退出码1

版本以锁文件为准。许可证先读已安装的包，读不到的用下面写明的，都没有就报错，不猜。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from email.parser import HeaderParser
from pathlib import Path

import source_inventory

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "third_party.md"

# 直接依赖在作品里干什么。新加了依赖却没写，这个脚本会报错。
ROLE = {
    "aiortc": "公司侧面试的音视频连接",
    "aiosqlite": "读写SQLite",
    "asyncpg": "读写PostgreSQL",
    "av": "音视频编解码",
    "beautifulsoup4": "从招聘网页里取正文",
    "fastapi": "HTTP接口",
    "httpx": "后端调工作流服务、读公开仓库和网页",
    "sniffio": "httpx底下要用，装上能省去每次白找它的时间",
    "openjiuwen": "智能体框架：工作流、智能体、护栏、上下文",
    "pillow": "处理图片",
    "pydantic": "校验请求和模型输出",
    "pyjwt": "登录令牌",
    "pypdf": "读PDF简历",
    "python-docx": "读Word简历",
    "python-dotenv": "读.env配置",
    "python-multipart": "接收上传的文件",
    "pywin32": "Windows上的系统朗读",
    "scikit-learn": "挑练习题时算文字相似度",
    "sqlalchemy": "数据库访问",
    "tzdata": "时区数据",
    "uvicorn": "运行HTTP服务",
    "websockets": "连接语音服务",
    "sherpa-onnx": "可选：本机语音合成",
    "numpy": "可选：本机语音合成",
    "pytest": "测试",
    "pytest-asyncio": "测试",
    "ruff": "代码检查",
    "@mediapipe/tasks-vision": "可选：在浏览器里看镜头前的姿态，画面不上传",
    "lucide-vue-next": "图标",
    "onnxruntime-web": "旧版工作区：浏览器里判断附和声",
    "pinyin-pro": "按读音纠正听错的术语",
    "three": "面试官形象",
    "vosk-browser": "旧版工作区：浏览器里的本机听写",
    "vue": "页面框架",
    "@tailwindcss/vite": "样式构建",
    "@types/three": "类型声明",
    "@vitejs/plugin-vue": "页面构建",
    "playwright": "浏览器测试",
    "tailwindcss": "样式",
    "typescript": "类型检查",
    "vite": "页面构建",
    "vue-tsc": "类型检查",
}

# 本机没装、或包里没写清许可证的，来自各自PyPI页面或源码仓库的LICENSE
KNOWN = {
    "docx2txt": "MIT",
    "httpx2-jsfetch": "BSD-3-Clause",
    "jeepney": "MIT",
    "openjiuwen": "Apache-2.0",
    "secretstorage": "BSD-3-Clause",
    "sherpa-onnx": "Apache-2.0",
    "sherpa-onnx-core": "Apache-2.0",
    "tiktoken": "MIT",
    "uvloop": "Apache-2.0 / MIT",
}

# 归到第三方的源码文件。只借用了其中一部分的也整份计入，宁可多算
COPIED = {
    **source_inventory.PUBLIC_EXTERNAL,
    **source_inventory.ATTRIBUTED,
    "backend/proofpilot/core/jobs.py": "Yuxi · MIT",
}

STATIC = """## 模型和在线服务

都不随仓库分发，按各自服务条款使用。换成别的兼容服务也能跑。

|名称和版本|来源|许可|作用|
|---|---|---|---|
|qwen3.8-flash|[阿里云百炼](https://bailian.console.aliyun.com/)|服务条款|默认的对话模型|
|qwen3.7-plus-2026-05-26|阿里云百炼|服务条款|专业追问和逐题讲评，可以留空|
|qwen-audio-3.1-asr-flash-streaming|阿里云百炼|服务条款|可选：听写|
|qwen-audio-3.1-tts-flash|阿里云百炼|服务条款|可选：面试官说话|
|Tavily搜索|[tavily.com](https://tavily.com/)|服务条款|可选：招聘网页读不出来时联网搜索，默认关闭|

## 单独下载的模型文件

不在仓库里，构建时下载，下载不到就跳过。

|名称和版本|来源|许可证|作用|
|---|---|---|---|
|Vosk中文小模型0.22|[alphacephei.com](https://alphacephei.com/vosk/models)|Apache-2.0|旧版工作区的本机听写|
|Face Landmarker、Pose Landmarker Lite|[MediaPipe](https://developers.google.com/edge/mediapipe/solutions/vision/face_landmarker)|见各自的模型卡|可选的镜头观察|
|backchannel-detector FP32|[Hugging Face](https://huggingface.co/pipecat-ai/backchannel-detector)|模型卡写BSD-2-Clause|旧版工作区判断附和声，要自己下载|

## 基础镜像

|名称和版本|来源|作用|
|---|---|---|
|python:3.12-slim、python:3.12-alpine|Docker Hub官方镜像|后端、工作流服务、构建|
|node:22-alpine|Docker Hub官方镜像|构建页面|
|nginx:1.27-alpine|Docker Hub官方镜像|提供页面|
|postgres:16-alpine|Docker Hub官方镜像|数据库|

## 内容和素材

- 学习卡参考了FastAPI文档（MIT）、OWASP Cheat Sheet（CC BY-SA 4.0）、OpenTelemetry文档（CC BY 4.0）和OpenAI两个开源仓库（MIT）。其中四张改编自OWASP，按CC BY-SA 4.0发布，其余代码和内容仍是Apache-2.0。逐张的出处和改动在`corpus/agent-app-dev/SOURCES.md`。
- 复盘评测的记录里各引用了一个函数：[invl/retry](https://github.com/invl/retry)的`__retry_internal`（Apache-2.0，Copyright 2014 invl）和[jpvanhal/inflection](https://github.com/jpvanhal/inflection)的`_irregular`（MIT，Copyright (C) 2012-2020 Janne Vanhala），后端测试里有改写过的小样。许可原文在`LICENSES/`。这两个库不是依赖。
- frontend/public/lychee-glass.webp由砺知项目团队进行视觉创意设计，使用OpenAI Image Generation辅助生成，并转换为透明背景WebP格式。
- frontend/public/lizhi.svg为砺知项目定制设计的SVG矢量品牌标志，采用AI辅助编程绘制。
"""


def key(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def installed() -> dict[str, dict]:
    """已安装包里写的许可证。别的系统专用的包本机装不上，沿用上次生成时读到的。"""
    found = {}
    if OUT.exists():
        for name, license_ in re.findall(r"^\|\[([^\]]+)\]\(https://pypi[^|]+\|[^|]+\|([^|]+)\|", OUT.read_text("utf-8"), re.MULTILINE):
            found[key(name)] = {"license": license_}
    for venv in (ROOT / "backend/.venv", ROOT / "services/jiuwen/.venv", ROOT / "packages/mindiff/.venv"):
        for meta in [*venv.glob("Lib/site-packages/*.dist-info/METADATA"), *venv.glob("lib/python*/site-packages/*.dist-info/METADATA")]:
            head = HeaderParser().parsestr(meta.read_text("utf-8", errors="replace"))
            stated = (head["License-Expression"] or "").strip()
            classed = [c.rsplit(" :: ", 1)[-1] for c in head.get_all("Classifier", []) if c.startswith("License ::")]
            classed = [c for c in classed if c != "OSI Approved"]
            loose = (head["License"] or "").strip()
            loose = loose if loose and "\n" not in loose and len(loose) < 60 else ""
            if license_ := stated or " / ".join(classed) or loose:
                found[key(head["Name"])] = {"license": license_}
    return found


def python_rows(lock: str, manifest: str, seen: dict) -> tuple[list, list]:
    project = tomllib.loads((ROOT / manifest).read_text("utf-8"))
    wanted = list(project["project"].get("dependencies", []))
    for group in project["project"].get("optional-dependencies", {}).values():
        wanted += group
    for group in project.get("dependency-groups", {}).values():
        wanted += group
    names = {key(re.match(r"[A-Za-z0-9._-]+", line)[0]) for line in wanted}
    direct, rest = [], []
    for package in tomllib.loads((ROOT / lock).read_text("utf-8"))["package"]:
        if "registry" not in package["source"]:
            continue
        name = key(package["name"])
        license_ = seen.get(name, {}).get("license") or KNOWN.get(name)
        row = (package["name"], package["version"], f"https://pypi.org/project/{package['name']}/{package['version']}/", license_)
        (direct if name in names else rest).append(row)
    return direct, rest


def node_rows() -> tuple[list, list]:
    packages = json.loads((ROOT / "frontend/package-lock.json").read_text("utf-8"))["packages"]
    names = {**packages[""].get("dependencies", {}), **packages[""].get("devDependencies", {})}
    direct, rest = [], []
    for where, package in packages.items():
        if not where:
            continue
        name = where.rsplit("node_modules/", 1)[-1]
        row = (name, package["version"], f"https://www.npmjs.com/package/{name}/v/{package['version']}", package.get("license"))
        (direct if where == f"node_modules/{name}" and name in names else rest).append(row)
    return direct, rest


def group_of(name: str) -> str | None:
    parts = name.split("/")
    if "tests" in parts or parts[-1].startswith("test_") or name.startswith(("benchmarks/", "corpus/")):
        return "测试和评测"
    for prefix, label in (
        ("backend/", "后端"),
        ("services/jiuwen/", "工作流服务"),
        ("packages/mindiff/", "执行引擎"),
        ("frontend/", "页面"),
    ):
        if name.startswith(prefix):
            return label
    return "脚本和其他"


def share() -> tuple[str, float]:
    totals, copied, big = {}, {}, {}
    for row in source_inventory.inventory()["files"]:
        group = group_of(row["file"])
        totals[group] = totals.get(group, 0) + row["nonblank"]
        if row["file"] in COPIED:
            copied[group] = copied.get(group, 0) + row["nonblank"]
            big[row["file"]] = row
    product = sum(n for g, n in totals.items() if g != "测试和评测")
    taken = sum(n for g, n in copied.items() if g != "测试和评测")
    size = sum(r["bytes"] for r in source_inventory.inventory()["files"] if group_of(r["file"]) != "测试和评测")
    taken_size = sum(r["bytes"] for r in big.values())
    lines = ["|部分|非空行|其中第三方|占比|", "|---|---|---|---|"]
    for group in sorted(totals, key=lambda g: -totals[g]):
        got = copied.get(group, 0)
        lines.append(f"|{group}|{totals[group]}|{got}|{got / totals[group]:.2%}|")
    lines.append(f"|**合计，不算测试和评测**|**{product}**|**{taken}**|**{taken / product:.2%}**|")
    percent = taken / product
    lines += [
        "",
        f"有一份第三方文件是压缩过的，一行就是整份代码，按行数会显得太少。按字节算，第三方占{taken_size / size:.2%}。",
        "",
        "|第三方文件|来源|非空行|字节|",
        "|---|---|---|---|",
    ]
    for name, row in sorted(big.items()):
        lines.append(f"|`{name}`|{COPIED[name]}|{row['nonblank']}|{row['bytes']}|")
    lines.append("")
    lines.append("`visemes.bin`是数据，不计入代码行数。`jobs.py`只有任务记录表的定义来自Yuxi，这里整份计入。")
    return "\n".join(lines), max(percent, taken_size / size)


def build() -> tuple[str, float]:
    seen = installed()
    tables = {
        "后端": python_rows("backend/uv.lock", "backend/pyproject.toml", seen),
        "工作流服务": python_rows("services/jiuwen/uv.lock", "services/jiuwen/pyproject.toml", seen),
        "执行引擎": python_rows("packages/mindiff/uv.lock", "packages/mindiff/pyproject.toml", seen),
        "页面": node_rows(),
    }
    problems = []
    for where, (direct, rest) in tables.items():
        problems += [f"{where}：{r[0]}没写作用" for r in direct if r[0] not in ROLE and key(r[0]) not in ROLE]
        problems += [f"{where}：{r[0]} {r[1]}没有许可证" for r in direct + rest if not r[3]]
    if problems:
        raise SystemExit("\n".join(problems))
    text, percent = share()
    body = [
        "# 第三方依赖声明",
        "",
        "这份文件由`scripts/third_party.py`从锁文件和已安装的包生成，不要手改，改脚本后重跑。",
        "",
        "## 代码占比",
        "",
        "下面的开源库都在安装时下载，仓库里没有它们的源码。真正放进仓库的第三方代码只有几个文件：",
        "",
        text,
        "",
        "统计的是Git里跟踪的源码文件，含注释，不含锁文件、图片和文档。",
        "",
        "## 直接使用的开源库",
        "",
    ]
    for where, (direct, _) in tables.items():
        body += [f"### {where}", "", "|名称|版本|许可证|作用|", "|---|---|---|---|"]
        body += [f"|[{n}]({u})|{v}|{lic}|{ROLE.get(n) or ROLE[key(n)]}|" for n, v, u, lic in sorted(direct, key=lambda r: key(r[0]))]
        body.append("")
    body += [STATIC.rstrip(), "", "## 间接依赖", "", "上面这些库自己带来的，仓库里没有直接用到。", ""]
    everything = {}
    for where, (_, rest) in tables.items():
        for n, v, u, lic in rest:
            everything.setdefault((n, v, u, lic), []).append(where)
    body += [f"<details><summary>共{len(everything)}个，点开看</summary>", "", "|名称|版本|许可证|用在|", "|---|---|---|---|"]
    for (n, v, u, lic), where in sorted(everything.items(), key=lambda kv: (key(kv[0][0]), kv[0][1])):
        body.append(f"|[{n}]({u})|{v}|{lic}|{'、'.join(where)}|")
    body += ["", "</details>", ""]
    return "\n".join(body), percent


if __name__ == "__main__":
    ask = argparse.ArgumentParser(description="生成第三方依赖声明docs/third_party.md。", epilog="不带参数会重写这个文件。")
    ask.add_argument("--check", action="store_true", help="只和现有文件比对，不改动")
    only_check = ask.parse_args().check
    text, percent = build()
    if only_check:
        same = OUT.is_file() and OUT.read_text(encoding="utf-8") == text
        print(f"{'和现有文件一致' if same else '和现有文件不一样，去掉--check重跑一次'}，仓库里的第三方代码占{percent:.2%}")
        sys.exit(0 if same else 1)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8", newline="\n")
    print(f"写好了{OUT.relative_to(ROOT).as_posix()}，仓库里的第三方代码占{percent:.2%}")
