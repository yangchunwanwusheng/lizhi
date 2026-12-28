"""命令行：在合并代码之前，确认你脑子里的那一版和仓库里的是同一版。"""

import argparse
import asyncio
import json
import locale
import os
import re
import subprocess
import sys
from pathlib import Path

from mindiff import __version__
from mindiff.analysis import NotAskable, list_functions
from mindiff.claims import GUIDE, BadProperty, build_bench, check
from mindiff.deck import build_deck
from mindiff.exam import examine
from mindiff.infer import NONE, UNSURE, Diagnosis, coverage, history, next_question, submit, verdict
from mindiff.render import difference
from mindiff.rules import BadRule, Rule

TEXT = {
    "zh": {
        "pick": "选一个函数", "inner": "{name}自己不做判断，把活交给了{inner}。下面从{name}调用，问的是{inner}里的行为。", "none": "这份代码里没有值得问的函数。", "when": "当", "ask": "这个函数会怎样？", "none_opt": "都不是", "unsure_opt": "说不准",
        "hint": "输入选项字母。没把握就在后面加问号，例如 b?", "number": "第{n}题", "again": "没看懂这个输入。", "then": "第二次调用：", "bye": "已退出，没有保存。",
        "gap": "你脑中的代码和仓库里的代码，差在第{line}行。", "maybe": "你脑中的代码可能和仓库里的不一样，最可疑的是第{line}行。", "aligned": "问到的{n}题，你都没看错。",
        "partial": "问到的{n}题，你答对了{right}题。", "unasked": "没问到的行有第{lines}行。",
        "unclear": "这几次回答没有指向同一处，暂时说不清差在哪。", "mine": "你以为", "real": "实际", "evidence": "依据", "said": "你押的", "ran": "实际运行",
        "ruled": "{total}种常见误解里，已经排除{n}种。", "explore": "正在运行 {name} 的{what}……", "versions": "各种可能版本", "changed": "这次改动涉及的函数",
        "nochange": "这段改动里没有值得问的函数。", "supported": "成立", "refuted": "不成立", "vacuous": "没有检查到", "insensitive": "没有真正检验到",
        "example": "反例", "breaks": "代码改成下面这样，这句话就不再成立", "matched": "核对了{m}种情形，共探查{t}种。",
        "admitted": "收录：换到没见过的代码里也成立。出题时用--rules带上它。", "personal": "只适用于这一个项目。", "rejected": "不收录。",
        "valid": "写法有效", "reproduces": "能复现当时的回答", "new": "目录里还没有", "travels": "换到别的代码也成立", "useful": "能认出持这种误解的人", "harmless": "不误伤理解正确的人",
    },
    "en": {
        "pick": "Pick a function", "inner": "{name} only passes the work on to {inner}. Calls go through {name}; the questions are about what {inner} does.", "none": "Nothing here is worth asking about.", "when": "When", "ask": "what does this function do?", "none_opt": "none of these", "unsure_opt": "not sure",
        "hint": "Type a letter. Add ? if you are guessing, e.g. b?", "number": "Question {n}", "again": "Sorry, I did not get that.", "then": "Second call: ", "bye": "Stopped. Nothing was saved.",
        "gap": "The code in your head and the code in the repo differ on line {line}.", "maybe": "Your picture may differ from the code. Line {line} is the most likely spot.", "aligned": "You got all {n} questions right.",
        "partial": "You got {right} of {n} questions right.", "unasked": "Lines not covered by these questions include {lines}.",
        "unclear": "Your answers do not point to a single spot, so there is no verdict yet.", "mine": "in your head", "real": "in the repo", "evidence": "Evidence", "said": "you said", "ran": "it ran",
        "ruled": "{n} of {total} common misreadings ruled out.", "explore": "Running {name} in {what} ...", "versions": "many versions", "changed": "Functions touched by this change",
        "nochange": "Nothing in this change is worth asking about.", "supported": "holds", "refuted": "does not hold", "vacuous": "checked nothing", "insensitive": "does not really test this",
        "example": "Counterexample", "breaks": "Change the code like this and the statement stops being true", "matched": "Checked {m} of {t} explored scenarios.",
        "admitted": "Admitted: it holds on code it has not seen. Pass it with --rules.", "personal": "Useful for this project only.", "rejected": "Rejected.",
        "valid": "well-formed", "reproduces": "reproduces the original answer", "new": "not in the catalogue yet", "travels": "carries over to other code", "useful": "identifies people who hold it", "harmless": "does not accuse people who are right",
    },
}
COLORS = {"bold": "1", "dim": "2", "red": "31", "green": "32", "yellow": "33", "cyan": "36"}


class Screen:
    def __init__(self, lang: str, color: bool):
        self.lang, self.color, self.words = lang, color, TEXT[lang]

    def paint(self, text: str, *styles: str) -> str:
        if not self.color or not styles:
            return text
        return "".join(f"\x1b[{COLORS[s]}m" for s in styles) + text + "\x1b[0m"

    def say(self, text: str = "", *styles: str, pad: int = 2) -> None:
        print(" " * pad + self.rich(text, *styles) if text else "")

    def rich(self, text: str, *styles: str) -> str:
        """反引号里的代码换个颜色。"""
        if not self.color:
            return text.replace("`", "")
        parts = text.split("`")
        return "".join(self.paint(p, "cyan") if i % 2 else self.paint(p, *styles) for i, p in enumerate(parts))

    def t(self, key: str, **args) -> str:
        return self.words[key].format(**args)

    def option(self, view: dict) -> list[str]:
        lines = []
        steps = view["steps"]
        if steps:
            shown = steps if len(steps) <= 8 else [*steps[:7], f"… ({len(steps)})"]
            lines.append(" → ".join(shown))
        lines.append(view["head"])
        lines += view.get("changed", [])
        if view.get("again"):
            inner = self.option(view["again"])
            lines.append(self.t("then") + inner[0])
            lines += inner[1:]
        return lines

    def diff(self, rows: list[dict]) -> None:
        for row in rows:
            mark, style = {"same": (" ", ("dim",)), "mine": ("-", ("red",)), "real": ("+", ("green",))}[row["kind"]]
            tail = f"   ← {self.t(row['kind'])}" if row["kind"] != "same" else ""
            print("    " + self.paint(f"{mark} {row['text']}", *style) + self.paint(tail, "dim"))


def pick_language(value: str) -> str:
    if value != "auto":
        return value
    named = os.environ.get("LC_ALL") or os.environ.get("LANG") or (locale.getlocale()[0] or "")
    return "zh" if named.lower().startswith(("zh", "chinese")) else "en"


def changed_functions(revision: str) -> list[tuple[Path, str, int]]:
    """从git差异里找出改动过的函数，按逻辑复杂程度排序。"""

    def git(*args):  # quotePath关掉，中文路径才会原样给出，不写成一串转义的数字
        return subprocess.run(["git", "-c", "core.quotePath=false", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", check=True).stdout

    top = Path(git("rev-parse", "--show-toplevel").strip())
    diff = git("diff", "-U0", "--no-color", revision, "--", "*.py")
    touched: dict[str, set[int] | None] = {}  # None：整个文件都是新的
    if ".." not in revision:  # 和工作区比时，还没git add的新文件也算；只比两个版本时不算
        touched = dict.fromkeys(filter(None, git("ls-files", "--others", "--exclude-standard", "--full-name", "-z", "--", "*.py").split("\0")))
    name = ""
    for line in diff.splitlines():
        if line.startswith("+++ "):
            name = line[6:].rstrip("\t") if line.startswith("+++ b/") else ""  # 路径里有空格时，git在后面加一个制表符
        elif line.startswith("@@") and name:
            start, _, size = re.search(r"\+(\d+)(,(\d+))?", line).groups()
            touched.setdefault(name, set()).update(range(int(start), int(start) + max(1, int(size or 1))))
    rows = []
    for path, lines in touched.items():
        full = top / path
        if not full.is_file():
            continue
        try:
            functions = list_functions(full.read_text(encoding="utf-8"))
        except (NotAskable, UnicodeDecodeError):
            continue
        rows += [(full, f["name"], f["weight"]) for f in functions if lines is None or lines & set(range(f["line_start"], f["line_end"] + 1))]
    return sorted(rows, key=lambda r: -r[2])


def choose(screen: Screen, functions: list[dict]) -> str:
    screen.say(screen.t("pick"), "bold")
    for n, f in enumerate(functions[:12], 1):
        screen.say(f"{n:>2}  {f['name']}  " + screen.paint(f"{f['line_start']}-{f['line_end']}  {f['summary']}", "dim"))
    while True:
        text = input("  > ").strip()
        if text.isdigit() and 1 <= int(text) <= min(12, len(functions)):
            return functions[int(text) - 1]["name"]
        if any(f["name"] == text for f in functions):
            return text
        screen.say(screen.t("again"), "yellow")


def ask(screen: Screen, q: dict):
    screen.say()
    screen.say(screen.t("number", n=q["number"]), "bold")
    screen.say(screen.t("when"))
    for line in q["conditions"]:
        screen.say("• " + line, pad=4)
    screen.say(screen.t("ask"))
    letters = "abcdefgh"
    for letter, option in zip(letters, q["options"], strict=False):
        rows = screen.option(option)
        print("    " + screen.paint(letter, "bold") + "  " + screen.rich(rows[0]))
        for row in rows[1:]:
            print("       " + screen.rich(row))
    print("    " + screen.paint("n", "bold") + "  " + screen.t("none_opt") + "    " + screen.paint("?", "bold") + "  " + screen.t("unsure_opt"))
    if q["number"] == 1:
        screen.say(screen.t("hint"), "dim")
    while True:
        text = input("  > ").strip().lower()
        if text in {"?", "？"}:
            return UNSURE, True
        sure = not text.endswith(("?", "？"))
        text = text.rstrip("?？ ")
        if text == "n":
            return NONE, sure
        if len(text) == 1 and text in letters[: len(q["options"])]:
            return q["options"][letters.index(text)]["id"], sure
        screen.say(screen.t("again"), "yellow")


def summary(deck, answers: list[dict]) -> dict:
    result = verdict(deck, answers)
    out = {"function": deck.entry, "line": deck.origin_line, **result, "history": history(deck, answers), "coverage": coverage(deck, answers)}
    if result["kind"] == "gap":
        v = deck.variant(result["variant"])
        out.update(line=deck.origin_line + v["line"] - 1, belief=v["belief"], fact=v["fact"], diff=difference(deck.body(), deck.body(v["id"]), 2))
    return out


def report(screen: Screen, out: dict) -> None:
    screen.say()
    if out["kind"] == "gap":
        screen.say(screen.t("gap" if out["firm"] else "maybe", line=out["line"]), "bold")
        screen.say()
        screen.diff(out["diff"])
        screen.say()
        screen.say(f"{screen.t('mine')}: {out['belief']}", "red")
        screen.say(f"{screen.t('real')}: {out['fact']}", "green")
    elif out["kind"] == "aligned":
        n, right = len(out["history"]), sum(h["matched"] for h in out["history"])
        screen.say(screen.t("aligned" if n == right else "partial", n=n, right=right), "bold", "green")
    else:
        screen.say(screen.t("unclear"), "bold")
    if lines := out["coverage"]["unasked"]:
        screen.say(screen.t("unasked", lines=("、" if screen.lang == "zh" else ", ").join(map(str, lines))), "dim")
    wrong = [h for h in out["history"] if not h["matched"] and h["choice"] != UNSURE]
    if wrong:
        screen.say()
        screen.say(screen.t("evidence"), "bold")
        for h in wrong:
            screen.say("• " + " / ".join(h["conditions"]))
            screen.say(f"{screen.t('said')}: {h['said_text']}", pad=4)
            screen.say(f"{screen.t('ran')}: {h['real_text']}", pad=4)
    screen.say()
    screen.say(screen.t("ruled", n=out["coverage"]["ruled_out"], total=out["coverage"]["total"]), "dim")


def load_rules(paths: list[str]) -> list[Rule]:
    rules = []
    for path in paths or []:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        rules += [Rule.load(item) for item in (data if isinstance(data, list) else [data])]
    return rules


async def quiz(screen: Screen, path: Path, entry: str, args) -> dict:
    screen.say(screen.t("explore", name=entry, what=screen.t("versions")), "dim")
    deck = await build_deck(path.read_text(encoding="utf-8"), entry, screen.lang, load_rules(args.rules))
    screen.say()
    screen.say(f"{entry}  " + screen.paint(f"{path}:{deck.origin_line}", "dim"), "bold")
    if deck.inner:
        screen.say(screen.t("inner", name=entry, inner=deck.inner), "dim")
    state = Diagnosis()
    while (q := next_question(deck, state)) is not None:
        choice, sure = ask(screen, q)
        submit(deck, state, q["scenario"], choice, sure)
    return summary(deck, state.answers)


async def run_quiz(screen: Screen, args) -> int:
    if args.diff is not None:
        found = changed_functions(args.diff)
        if not found:
            screen.say(screen.t("nochange"))
            return 0
        screen.say(screen.t("changed"), "bold")
        for path, name, _ in found[:8]:
            screen.say(f"{name}  {path}", "dim")
        targets = [(path, name) for path, name, _ in found[: args.limit]]
    else:
        name, _, entry = args.target.partition("::")
        path = Path(name)
        if not entry:
            functions = list_functions(path.read_text(encoding="utf-8"))
            if not functions:
                screen.say(screen.t("none"))
                return 0
            entry = choose(screen, functions)
        targets = [(path, entry)]
    worst, results = 0, []
    for path, entry in targets:
        try:
            out = await quiz(screen, path, entry, args)
        except NotAskable as error:
            screen.say(f"{entry}: {error.text(screen.lang)}", "yellow")
            continue
        results.append({"file": str(path), **out})
        report(screen, out)
        worst = max(worst, {"aligned": 0, "unclear": 1, "gap": 2}[out["kind"]])
    if args.json:
        Path(args.json).write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    if not results:
        return 1
    return worst if args.strict else 0


async def run_check(screen: Screen, args) -> int:
    name, _, entry = args.target.partition("::")
    bench = await build_bench(Path(name).read_text(encoding="utf-8"), entry, screen.lang)
    result = check(bench, args.when, args.expect)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["status"] == "supported" else 2
    screen.say(screen.t(result["status"]), "bold", "green" if result["status"] == "supported" else "red")
    screen.say(screen.t("matched", m=result["matched"], t=result["total"]), "dim")
    if result.get("message"):
        screen.say(result["message"])
    for item in result.get("examples", [])[:1]:
        screen.say(screen.t("example") + ": " + " / ".join(item["conditions"]))
        screen.say(item["text"], pad=4)
    if result.get("killed"):
        screen.say(screen.t("breaks") + ": " + result["killed"][0]["belief"])
    return 0 if result["status"] == "supported" else 2


async def run_learn(screen: Screen, args) -> int:
    corpus = []
    folder = Path(args.corpus) if args.corpus else Path(__file__).with_name("corpus")
    for path in sorted(folder.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        try:
            corpus += [{"name": f"{path.stem}.{f['name']}", "entry": f["name"], "source": source} for f in list_functions(source)[:3]]
        except NotAskable:
            continue
    code = 0
    for rule in load_rules([args.rule]):
        result = await examine(rule, corpus)
        screen.say(rule.id, "bold")
        for row in result["checks"]:
            facts = ", ".join(f"{k}={v}" for k, v in row.items() if k not in {"name", "passed"})
            screen.say(("✓ " if row["passed"] else "✗ ") + screen.t(row["name"]) + (f"  ({facts})" if facts else ""), "green" if row["passed"] else "red")
        screen.say(screen.t(result["status"]))
        code = code or (0 if result["status"] == "admitted" else 2)
    return code


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mindiff", description="The code in your head vs. the code in your repo.")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--lang", choices=["auto", "zh", "en"], default="auto")
    parser.add_argument("--no-color", action="store_true")
    commands = parser.add_subparsers(dest="command")
    q = commands.add_parser("quiz", help="answer a few predictions and see where your picture differs (default)")
    q.add_argument("target", nargs="?", help="file.py or file.py::function")
    q.add_argument("--diff", nargs="?", const="HEAD", metavar="REV", help="ask about functions changed since REV")
    q.add_argument("--limit", type=int, default=1, help="how many changed functions to ask about")
    q.add_argument("--rules", action="append", metavar="JSON", help="extra misconception rules")
    q.add_argument("--json", metavar="FILE", help="write the result to FILE")
    q.add_argument("--strict", action="store_true", help="exit non-zero when a gap is found")
    c = commands.add_parser("check", help="test one statement about a function by running it", epilog=GUIDE, formatter_class=argparse.RawDescriptionHelpFormatter)
    c.add_argument("target", help="file.py::function")
    c.add_argument("--when", default="True")
    c.add_argument("--expect", required=True)
    c.add_argument("--json", action="store_true")
    r = commands.add_parser("learn", help="decide whether a misconception rule deserves to be remembered")
    r.add_argument("rule", help="JSON file with one rule or a list")
    r.add_argument("--corpus", help="folder of held-out Python files")
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    names, head = {"quiz", "check", "learn", "-h", "--help", "--version"}, 0
    while head < len(argv) and argv[head] in {"--lang", "--no-color"}:
        head += 2 if argv[head] == "--lang" else 1
    if head >= len(argv) or argv[head] not in names:
        argv.insert(head, "quiz")
    parser = build_parser()
    args = parser.parse_args(argv)
    screen = Screen(pick_language(args.lang), not args.no_color and "NO_COLOR" not in os.environ and sys.stdout.isatty())
    if args.command == "quiz" and not args.target and args.diff is None:
        parser.print_help()
        return 1
    try:
        return asyncio.run({"quiz": run_quiz, "check": run_check, "learn": run_learn}[args.command](screen, args))
    except (NotAskable, BadProperty, BadRule) as error:
        screen.say(error.text(screen.lang), "yellow")
        return 1
    except (FileNotFoundError, IsADirectoryError, PermissionError, UnicodeDecodeError, subprocess.CalledProcessError) as error:
        screen.say(str(error), "yellow")
        return 1
    except (KeyboardInterrupt, EOFError):
        screen.say()
        screen.say(screen.t("bye"), "dim")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
