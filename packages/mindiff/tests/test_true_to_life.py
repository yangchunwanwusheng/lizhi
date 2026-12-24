"""替身和真东西不一样的地方，不能算成这段代码的表现：说对的人会因此被判成说错。"""

import asyncio

import pytest

from mindiff import NotAskable, build_bench
from mindiff.claims import example

run = asyncio.run


def told(source, entry):
    """每个情形的条件和结果，写成给人看的那句话。"""
    bench = run(build_bench(source, entry))
    return [("；".join(e["conditions"]), e["text"]) for e in (example(bench, i) for i in range(len(bench.scenarios)))]


def results(source, entry):
    return {text for _, text in told(source, entry)}


# ---- 退出 ----

LEAVES = '''import argparse
import sys


def main(path):
    if not path.is_file():
        sys.exit("没有这个文件")
    return path.read_text()


def load(path, reader):
    try:
        if not path:
            raise SystemExit("没有路径")
        return reader.read(path)
    except Exception:
        return None


def early(n):
    try:
        if n > 3:
            sys.exit(2)
    except:
        return "caught"
    return n


def loop(client):
    try:
        return client.fetch()
    except KeyboardInterrupt:
        return "stopped"
    except Exception:
        return "failed"


def cli(argv):
    parser = argparse.ArgumentParser()
    args = parser.parse_args(argv)
    if args.jobs < 1:
        parser.error("jobs要大于0")
    return args.jobs


def plain(ok):
    if not ok:
        exit(1)
    return "go"
'''


@pytest.mark.parametrize(("entry", "leaving", "never"), [
    ("main", "抛出`SystemExit`", "然后抛出`SystemExit`，然后返回"),
    ("cli", "抛出`SystemExit`", "返回`0`"),
    ("plain", "抛出`SystemExit`", "抛出`NameError`"),
    ("load", "抛出`SystemExit`", "抛出`TypeError`"),
])
def test_leaving_stops_the_code(entry, leaving, never):
    texts = results(LEAVES, entry)
    assert any(leaving in t for t in texts), texts
    assert not any(never in t for t in texts), texts


def test_the_exit_is_not_followed_by_more_work():
    for one in (part for text in results(LEAVES, "main") for part in text.split("。")):
        assert "sys.exit" not in one or "read_text" not in one, one


def test_a_bare_except_does_catch_an_exit():
    texts = results(LEAVES, "early")
    assert any("返回`'caught'`" in t for t in texts) and not any("SystemExit" in t for t in texts), texts


def test_catching_ctrl_c_leaves_other_failures_alone():
    texts = results(LEAVES, "loop")
    assert any("返回`'failed'`" in t for t in texts) and not any("TypeError" in t for t in texts), texts


ARGV = '''import sys


def main(run):
    if len(sys.argv) > 1:
        return run(sys.argv[1])
    return "用法"
'''


def test_the_command_line_is_part_of_the_condition():
    rows = told(ARGV, "main")
    usage = [c for c, t in rows if "用法" in t]
    assert usage and all("argv" in c for c in usage), rows
