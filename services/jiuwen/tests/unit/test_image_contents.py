"""镜像要带上全部服务代码，锁文件里的本地路径在镜像里也要找得到。漏一样，docker compose up就起不来。"""

import re
import tomllib
from fnmatch import fnmatch
from pathlib import Path, PurePosixPath

SERVICE = Path(__file__).resolve().parents[2]
DOCKERFILE = (SERVICE / "Dockerfile").read_text("utf-8")


def test_every_package_the_service_can_import_reaches_the_image():
    rules = [line.strip() for line in (SERVICE / ".dockerignore").read_text("utf-8").splitlines()]
    rules = [line for line in rules if line and not line.startswith("#")]
    code = {path.name for path in SERVICE.glob("*.py")} | {path.parent.name for path in SERVICE.glob("*/__init__.py")}
    kept = {name for name in code - {"tests"} if not any(fnmatch(name, rule) for rule in rules)}
    assert kept == code - {"tests"}
    assert re.search(r"^COPY \. \./$", DOCKERFILE, re.MULTILINE)


def test_local_packages_resolve_inside_the_image():
    home = re.search(r"^WORKDIR (\S+)$", DOCKERFILE, re.MULTILINE)[1]
    sources = tomllib.loads((SERVICE / "pyproject.toml").read_text("utf-8"))["tool"]["uv"]["sources"]
    for name, source in sources.items():
        where = list(PurePosixPath(home).parts[1:])
        for step in PurePosixPath(source["path"]).parts:
            if step == "..":
                assert where, f"{name}的路径超出了镜像的根目录，uv会拒绝"
                where.pop()
            else:
                where.append(step)
        assert f"COPY --from={name} . /{'/'.join(where)}\n" in DOCKERFILE
