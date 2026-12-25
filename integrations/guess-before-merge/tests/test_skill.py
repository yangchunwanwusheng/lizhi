"""不联网，不用装别的包：python -m unittest discover -s tests"""
import ast
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path[:0] = [str(HERE), str(HERE / "scripts")]
import build  # noqa: E402
import guess  # noqa: E402

EXAMPLE = HERE / "references/example.py"
THREE_CALLS = "调用`client.post` → 等待1秒 → 调用`client.post` → 等待2秒 → 调用`client.post` → "


def run(*args, script=HERE / "scripts/guess.py", python=(sys.executable,), **options):
    done = subprocess.run([*python, str(script), *map(str, args)], capture_output=True, timeout=120, **options)
    assert not done.stderr, done.stderr.decode("utf-8", "replace")
    return json.loads(done.stdout.decode("utf-8")), done.returncode


def believes_every_error_is_retried(question):
    """记成“出错就重试”的人。"""
    when = " ".join(question["when"])
    if "attempts`是`0" in when:
        return "直接返回`None`"
    error = "TimeoutError" if "没有响应" in when else re.search(r"抛出`(\w+)`", when).group(1)
    return ("两次都是：" if "连续调用两次" in when else "") + THREE_CALLS + f"抛出`{error}`"


def knows_the_code(question):
    """只有超时才重试，别的错误直接抛出。"""
    when = " ".join(question["when"])
    if "没有响应" in when or "TimeoutError" in when or "attempts`是`0" in when:
        return believes_every_error_is_retried(question)
    error = re.search(r"抛出`(\w+)`", when).group(1)
    return ("两次都是：" if "连续调用两次" in when else "") + f"调用`client.post` → 抛出`{error}`"


class Case(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="合并前 "))  # 路径带中文和空格
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.session = self.folder / "进度.json"

    def write(self, name, text):
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def play(self, target, mind, **options):
        """照mind说的一路答完，返回每一步的输出。"""
        steps = [run("start", target, "--session", self.session, **options)[0]]
        while steps[-1]["status"] == "question":
            question = steps[-1]["question"]
            letters = {o["text"]: o["letter"] for o in question["options"]}
            steps.append(run("answer", letters[mind(question)], "--question", question["number"], "--session", self.session, **options)[0])
        return steps


class Walk(Case):
    def test_misremembering_is_traced_to_the_line(self):
        end = self.play(f"{EXAMPLE}::call_model", believes_every_error_is_retried)[-1]
        self.assertEqual((end["result"], end["sure"], end["function"]), ("gap", True, "call_model"))
        self.assertEqual(EXAMPLE.read_text(encoding="utf-8").splitlines()[end["line"] - 1].strip(), "except TimeoutError:")
        self.assertEqual([r[0] + r[1:].strip() for r in end["diff"] if r[0] in "+-"], ["-except Exception:", "+except TimeoutError:"])
        self.assertTrue(end["say"].startswith(f"差在`example.py`第{end['line']}行。"))
        for row in end["questions"]:
            self.assertEqual(row["really"], knows_the_code(row))
        shown = json.loads((HERE / "references/output.md").read_text(encoding="utf-8").split("```json\n")[1].split("```")[0])
        self.assertEqual(shown, {k: end[k] for k in shown})  # 说明里抄的结论要和真的一样

    def test_right_answers_end_after_three(self):
        steps = self.play(f"{EXAMPLE}::call_model", knows_the_code)
        self.assertEqual((steps[-1]["result"], len(steps[-1]["questions"])), ("aligned", 3))
        self.assertTrue(all(row["same"] for row in steps[-1]["questions"]))
        self.assertTrue(steps[-1]["say"].startswith("对得上"))
        self.assertNotIn("diff", steps[-1])

    def test_nothing_gives_the_answer_away(self):
        right = self.play(f"{EXAMPLE}::call_model", knows_the_code)[:-1]
        wrong = self.play(f"{EXAMPLE}::call_model", believes_every_error_is_retried)[:-1]
        for step in right + wrong:
            self.assertEqual(set(step), {"status", "session", "function", "file", "question", "say"})
            self.assertEqual(set(step["question"]), {"number", "when", "options"})
            for option in step["question"]["options"]:
                self.assertEqual(set(option), {"letter", "text"})
            for word in ("猜对", "猜错", "实际", "对得上", "except"):
                self.assertNotIn(word, step["say"])

    def test_session_file_does_not_show_the_answer(self):
        run("start", f"{EXAMPLE}::call_model", "--session", self.session)
        text = self.session.read_text(encoding="utf-8")
        self.assertIn("不要打开", text)
        for word in ("TimeoutError", "client.post", "attempt", "base", "scenarios"):
            self.assertNotIn(word, text)

    def test_not_sure_three_times_stops_and_shows_what_happens(self):
        out = run("start", f"{EXAMPLE}::call_model", "--session", self.session)[0]
        for _ in range(3):
            self.assertEqual(out["status"], "question")
            out = run("answer", "说不准", "--session", self.session)[0]
        self.assertEqual((out["status"], out["result"]), ("done", "unclear"))
        self.assertNotIn("你以为", out["say"])
        self.assertEqual([r["you_said"] for r in out["questions"]], ["说不准"] * 3)
        for row in out["questions"]:
            self.assertIn(row["really"], out["say"])

    def test_answers_that_are_not_recorded(self):
        first = run("start", f"{EXAMPLE}::call_model", "--session", self.session)[0]["question"]
        for args, code in ((("Z",), "bad_choice"), (("会重试吧",), "bad_choice"), (("A", "--question", "2"), "wrong_question")):
            out, exit_code = run("answer", *args, "--session", self.session)
            self.assertEqual((out["code"], exit_code, out["question"]), (code, 2, first))
        now = run("status", "--session", self.session)[0]
        self.assertEqual((now["answered"], now["question"]), (0, first))

    def test_stop_removes_the_session(self):
        run("start", f"{EXAMPLE}::call_model", "--session", self.session)
        self.assertEqual(run("stop", "--session", self.session)[0]["status"], "stopped")
        self.assertFalse(self.session.exists())
        self.assertEqual(run("status", "--session", self.session)[0]["code"], "no_session")

    def test_other_files_are_never_replaced_or_deleted(self):
        mine = self.write("mine.json", '{"data": "别动我"}')
        for args in (("start", f"{EXAMPLE}::call_model"), ("answer", "A"), ("stop",)):
            self.assertEqual(run(*args, "--session", mine)[0]["code"], "bad_session")
        self.assertEqual(mine.read_text(encoding="utf-8"), '{"data": "别动我"}')

    def test_says_so_when_the_file_changed_meanwhile(self):
        path = self.write("retry.py", EXAMPLE.read_text(encoding="utf-8"))
        run("start", f"{path}::call_model", "--session", self.session)
        path.write_text("# 新加的一行\n" + path.read_text(encoding="utf-8"), encoding="utf-8")
        for _ in range(3):
            out = run("answer", "?", "--session", self.session)[0]
        self.assertTrue(out["stale"])
        self.assertIn("文件又改过", out["say"])


class CannotAsk(Case):
    def test_reason_is_given(self):
        path = self.write("plain.py", "def add(a, b):\n    return a + b\n\n\ndef odd(x):\n    return eval(x) if x else 0\n")
        for name, reason in (("add", "没有分支"), ("odd", "eval")):
            out, code = run("start", f"{path}::{name}", "--session", self.session)
            self.assertEqual((out["status"], code), ("cannot_ask", 0))
            self.assertIn(reason, out["say"])
            self.assertFalse(self.session.exists())

    def test_broken_file(self):
        out = run("start", f"{self.write('broken.py', 'def f(:')}::f")[0]
        self.assertEqual(out["status"], "cannot_ask")
        self.assertIn("第1行有语法错误", out["say"])

    def test_wrong_name_lists_the_functions(self):
        for target in (EXAMPLE, f"{EXAMPLE}::call_modle"):
            out, code = run("start", target)
            self.assertEqual((out["code"], code, out["functions"]), ("no_function", 2, ["call_model（第5行）"]))
        self.assertEqual(run("start", self.folder / "没有.py")[0]["code"], "unreadable")
        self.assertEqual(run("start")[0]["code"], "usage")


@unittest.skipUnless(shutil.which("git"), "没有git")
class Changes(Case):
    def setUp(self):
        super().setUp()
        self.git("init", "-q")

    def git(self, *args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.autocrlf=false", *args], cwd=self.folder, check=True, capture_output=True, encoding="utf-8").stdout

    def test_only_changed_functions_and_nothing_written(self):
        steady = "def steady(items):\n    for item in items:\n        if item > 3:\n            return item\n    return None\n\n\n"
        path = self.write("源码/重试.py", steady + EXAMPLE.read_text(encoding="utf-8"))
        self.git("add", ".")
        self.git("commit", "-qm", "first")
        self.assertEqual(run("start", "--diff", "--repo", self.folder)[0]["code"], "no_change")
        path.write_text(path.read_text(encoding="utf-8").replace("timeout=10", "timeout=20"), encoding="utf-8")
        before = self.git("status", "--porcelain", "-uall")
        out = run("start", "--diff", cwd=path.parent)[0]  # 在子目录里也找得到
        self.addCleanup(lambda: Path(out["session"]).unlink(missing_ok=True))
        self.assertEqual((Path(out["file"]).name, out["function"]), ("重试.py", "call_model"))
        self.assertNotIn("also_changed", out)
        self.assertEqual(self.git("status", "--porcelain", "-uall"), before)

    def test_new_file_not_yet_added_and_tests_come_last(self):
        self.write("a.txt", "x")
        self.git("add", ".")
        self.git("commit", "-qm", "first")
        body = EXAMPLE.read_text(encoding="utf-8")
        self.write("tests/test_new.py", body.replace("call_model", "test_model"))
        self.write("new.py", body)
        rows = [name for _, _, name in guess.changed_functions(self.folder, "HEAD")]
        self.assertEqual(rows, ["new.py::call_model", "tests/test_new.py::test_model"])

    def test_skips_the_ones_it_cannot_ask(self):
        self.write("a.txt", "x")
        self.git("add", ".")
        self.git("commit", "-qm", "first")
        self.write("new.py", "def odd(x):\n    for a in x:\n        for b in a:\n            if b and a or x:\n                eval(b)\n    return len(x) if x else max(a, b, len(x))\n\n\n" + EXAMPLE.read_text(encoding="utf-8"))
        out = run("start", "--diff", "--repo", self.folder, "--session", self.session)[0]
        self.assertEqual((out["function"], [s["function"] for s in out["skipped"]]), ("call_model", ["new.py::odd"]))

    def test_unknown_revision(self):
        self.assertEqual(run("start", "--diff", "没有这个版本", "--repo", self.folder)[0]["code"], "git_failed")


class Wording(unittest.TestCase):
    def test_old_python_is_told_what_to_do(self):
        ast.parse((HERE / "scripts/guess.py").read_text(encoding="utf-8"), feature_version=(3, 8))  # 旧版本也得先读得懂，才说得出原因
        with mock.patch.object(sys, "version_info", (3, 9, 1)), self.assertRaises(guess.Problem) as caught:
            guess.load_engine()
        self.assertEqual(caught.exception.code, "old_python")

    def test_answers_people_type(self):
        for text, meant in {"b": (1, True), " Ｂ。": (1, True), "选B": (1, True), "我选 b": (1, True), "B?": (1, False), "b？": (1, False), "D": (guess.NONE, True), "都不是": (guess.NONE, True),
                            "说不准": (guess.UNSURE, True), "？": (guess.UNSURE, True), "不知道": (guess.UNSURE, True), "E": None, "AB": None, "": None, "会报错": None}.items():
            self.assertEqual(guess.understand(text, 3), meant, text)

    def test_defaults_are_told_unless_already_mentioned(self):
        source = "class A:\n    def f(self, a, b=1, *, c='x', d=None):\n        pass\n"
        self.assertEqual(guess.defaults(source, "A.f", ["`c`是`'y'`"]), ["`b=1`", "`d=None`"])

    def test_two_rounds_and_silent_outcomes(self):
        quiet, loud = {"kind": "raise", "head": "抛出`E`", "steps": []}, {"kind": "raise", "head": "抛出`E`", "steps": ["调用`f`"]}
        self.assertEqual(guess.told({**loud, "again": loud}, True), "两次都是：调用`f` → 抛出`E`")
        self.assertEqual(guess.told({**loud, "again": quiet}, True), "第一次：调用`f` → 抛出`E`；第二次：直接抛出`E`")
        self.assertEqual(guess.told(quiet, False), "抛出`E`")

    def test_long_common_part_is_written_once(self):
        long = [f"调用`{n}`" for n in "abcd"]
        self.assertEqual(guess.shared_steps([{"steps": ["调用`x`", *long]}, {"steps": long}]), (long, False))
        self.assertEqual(guess.shared_steps([{"steps": [*long, "调用`x`"]}, {"steps": long}]), (long, True))
        self.assertEqual(guess.shared_steps([{"steps": long[:3]}, {"steps": long}]), ([], True))


class Enough(unittest.TestCase):
    def test_stops_at_three_even_if_the_engine_would_go_on(self):
        engine = guess.load_engine()
        source = (HERE.parents[1] / "packages/mindiff/src/mindiff/corpus/create_order.py").read_text(encoding="utf-8")
        deck, state = asyncio.run(engine.build_deck(source, "create_order")), engine.Diagnosis()
        for number in range(3):
            self.assertFalse(guess.enough(engine, deck, state), number)
            raw = engine.next_question(deck, state)
            engine.submit(deck, state, raw["scenario"], deck.scenarios[raw["scenario"]]["base"])
        self.assertIsNotNone(engine.next_question(deck, state))
        self.assertTrue(guess.enough(engine, deck, state))


class Folded(Case):
    def test_folded_options_still_differ_and_the_ending_is_written_in_full(self):
        path = self.write("tidy.py", """import os, pathlib, shutil, subprocess


def tidy(folder, force=False):
    if force:
        os.remove("a.txt")
        shutil.rmtree("b")
    for name in ["c", "d"]:
        pathlib.Path(name).write_text("x")
        with open(name) as f:
            f.write("x")
    subprocess.run(["true"])
    log.info("done")
    if folder:
        return 1
    return 2
""")
        out, folded = run("start", f"{path}::tidy", "--session", self.session)[0], 0
        self.assertIn("写日志、打点这类调用不列在选项里", out["say"])
        while out["status"] == "question":
            texts = [o["text"] for o in out["question"]["options"]]
            self.assertEqual(len(set(texts)), len(texts))
            if "shared" in out["question"]:
                folded += 1
                self.assertIn(out["question"]["shared"], out["say"])
            out = run("answer", "说不准", "--session", self.session)[0]
        self.assertTrue(folded)
        self.assertIn("调用`subprocess.run`", out["questions"][0]["really"])
        self.assertNotIn("同一段", out["say"])


class Documents(unittest.TestCase):
    def test_commands_in_the_documents_are_real(self):
        found = 0
        for name in ("SKILL.md", "README.md"):
            for line in re.findall(r"^python .*guess\.py\S* (.+)$", (HERE / name).read_text(encoding="utf-8"), re.M):
                guess.build_parser().parse_args([part.strip('"') for part in re.findall(r'"[^"]*"|\S+', line)])
                found += 1
        self.assertGreaterEqual(found, 5)

    def test_every_error_code_is_explained(self):
        codes = set(re.findall(r'Problem\("(\w+)"', (HERE / "scripts/guess.py").read_text(encoding="utf-8")))
        text = (HERE / "references/output.md").read_text(encoding="utf-8")
        listed = set(re.findall(r"`(\w+)`", "".join(row.split("|")[1] for row in text.split("## 出错")[1].splitlines() if row.startswith("|"))))
        self.assertEqual(listed - {"code"}, codes)


class Package(Case):
    def test_runs_from_the_zip_with_a_bare_python(self):
        build.build(self.folder / "out")
        with zipfile.ZipFile(self.folder / "out/guess-before-merge.zip") as package:
            names = package.namelist()
            package.extractall(self.folder / "别处")
        self.assertEqual({n.split("/")[0] for n in names}, {"guess-before-merge"})
        self.assertFalse([n for n in names if "corpus" in n or "test" in n or n.endswith(".pyc")])
        shutil.rmtree(self.folder / "out")
        root = self.folder / "别处/guess-before-merge"
        before = sorted(root.rglob("*"))
        bare = {"python": (sys.executable, "-I", "-S"), "script": root / "scripts/guess.py", "cwd": self.folder,
                "env": {k: v for k, v in os.environ.items() if k in {"SYSTEMROOT", "TEMP", "TMP"}} | {"LC_ALL": "C"}}
        self.assertEqual(self.play(f"{root / 'references/example.py'}::call_model", believes_every_error_is_retried, **bare)[-1]["line"], 9)
        self.assertEqual(sorted(root.rglob("*")), before)  # 装在哪里都不留缓存

    def test_same_content_same_zip_and_foreign_folder_is_kept(self):
        packs = []
        for _ in range(2):
            build.build(self.folder)
            packs.append((self.folder / "guess-before-merge.zip").read_bytes())
        self.assertEqual(*packs)
        (self.folder / "x/guess-before-merge").mkdir(parents=True)
        with self.assertRaises(SystemExit):
            build.build(self.folder / "x")


if __name__ == "__main__":
    unittest.main()
