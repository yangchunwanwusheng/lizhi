"""把插件“真跑一下”里负责执行的部分原样带进技能，免得用的人还要另装插件。

用法：python sync_engine.py <run-and-see插件目录>
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

source, target = Path(sys.argv[1]).resolve(), Path(__file__).resolve().parent / "mock-interview-swarm/scripts/run_and_see_core"
shutil.rmtree(target, ignore_errors=True)
for part in ("runtime", "engine"):
    shutil.copytree(source / part, target / part, ignore=shutil.ignore_patterns("__pycache__"))
commit = subprocess.run(["git", "-C", str(source), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
version = json.loads((source / "manifest.json").read_text("utf-8"))["version"]
(target / "FROM.json").write_text(json.dumps({"plugin": "run-and-see", "version": version, "commit": commit}, indent=2) + "\n", "utf-8", newline="\n")
