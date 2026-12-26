from types import SimpleNamespace

from proofpilot.domain import casefile, mind_sources

SHELL = '''import subprocess


def run(cmd):
    try:
        done = subprocess.run(cmd)
        if done.stderr:
            return 1
    except FileNotFoundError:
        return 127
    return done.returncode


def install(platform):
    code = run(["tool", platform])
    return code == 0
'''


def test_a_thin_function_is_listed_at_its_own_line():
    """install只是调用run，两段一起摆出来，代码从第4行起，可是install自己写在第14行。"""
    row = next(r for r in mind_sources.pick({"a.py": SHELL}) if r["entry"] == "install")
    assert row["inner"] == "run" and row["line"] == 4 and row["at"] == 14 and row["last"] == 16


def test_stopping_either_half_stops_the_function():
    """他停用的是install那几行，或者run那几行，这个函数都不再用。"""
    row = next(r for r in mind_sources.pick({"a.py": SHELL}) if r["entry"] == "install")
    for line, hit in ((14, True), (5, True), (1, False), (17, False)):
        assert casefile._within(SimpleNamespace(path="a.py", line=line, excerpt="x"), row) is hit


def test_scans_saved_before_get_the_right_line_too():
    rows = [{k: v for k, v in r.items() if k not in {"at", "last"}} for r in mind_sources.pick({"a.py": SHELL})]
    assert {r["entry"]: r.get("at", r["line"]) for r in mind_sources.from_scan({"functions": rows})}["install"] == 14
