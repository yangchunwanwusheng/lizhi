"""合并前猜一遍：请人猜改好的函数在几种情况下会怎样，再和真实运行的结果对照。

每次调用只做一步，结果是一段JSON，写到标准输出。只用Python标准库，不联网，不需要模型。

    python guess.py start 文件.py::函数            开始，返回第一题
    python guess.py start --diff                   从还没提交的改动里挑一个函数
    python guess.py answer B --session 进度文件     回答，返回下一题或结论
    python guess.py status --session 进度文件       看进度
    python guess.py stop --session 进度文件         不猜了，删掉进度文件
"""
import argparse
import ast
import asyncio
import base64
import difflib
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import tokenize
import unicodedata
import zlib
from pathlib import Path

sys.dont_write_bytecode = True  # Skill可能就装在用户的仓库里，不在那里留缓存文件
HERE = Path(__file__).resolve().parent
PREFIX = "guess-before-merge-"
WARNING = "合并前猜一遍的进度文件。里面有还没答的题的答案，不要打开、不要解码、不要转述。"
LETTERS = "ABCDEFGH"
UNSURE, NONE = "unsure", "none"
UNSURE_WORDS = {"?", "说不准", "不确定", "不知道", "不清楚", "没把握", "猜不出", "unsure"}
NONE_WORDS = {"都不是", "以上都不是", "都不对", "none"}
DEFAULTS = "没提到的参数用默认值："
QUIET = re.compile(r"\b(_?logger|_?log|logging|LOGGER|LOG|tracer|metrics|console)\.\w+\(")  # 引擎不把这些算成动作
REPEAT = "用同样的参数连续调用两次"  # 引擎的原话
TRIES = 5  # 从改动里挑函数时，最多试几个


class Problem(Exception):
    """说得清原因的失败。text直接给人看。"""

    def __init__(self, code, text, **more):
        super().__init__(text)
        self.code, self.text, self.more = code, text, more


def load_engine():
    """打好的包用自带的引擎，在仓库里用packages/mindiff。"""
    if sys.version_info < (3, 11):
        raise Problem("old_python", "需要Python 3.11或更新，现在是%d.%d。换一个Python再运行。" % sys.version_info[:2])
    for folder in (HERE / "engine", *(p / "packages/mindiff/src" for p in HERE.parents)):
        if (folder / "mindiff/__init__.py").is_file():
            sys.path.insert(0, str(folder))
            import mindiff
            return mindiff
    raise Problem("no_engine", "找不到引擎。请用打好的包，或者在仓库里运行。")


# ---- 找函数 ----

def read_source(path):
    try:
        with tokenize.open(path) as handle:  # 认得BOM和文件开头写的编码
            return handle.read()
    except (OSError, SyntaxError, UnicodeDecodeError) as error:
        raise Problem("unreadable", f"读不了{path}：{error}") from error


def functions_in(source):
    """(名字, 起始行, 结束行, 有几处判断和调用)。类里的方法写成类名.方法名。"""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    found = {}
    for node in tree.body:
        inside = node.body if isinstance(node, ast.ClassDef) else [node]
        for item in inside:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = f"{node.name}.{item.name}" if item is not node else item.name
                weight = sum(isinstance(n, (ast.If, ast.IfExp, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.BoolOp, ast.comprehension, ast.Call)) for n in ast.walk(item))
                first = min([item.lineno, *(d.lineno for d in item.decorator_list)])
                found[name] = (name, first, item.end_lineno, weight)
    return list(found.values())


def git(repo, *args):
    try:
        done = subprocess.run(["git", "-c", "core.quotepath=false", *args], cwd=repo, capture_output=True, encoding="utf-8", errors="replace")
    except (FileNotFoundError, NotADirectoryError) as error:
        raise Problem("no_git", f"没法运行git：{error}") from error
    if done.returncode:
        raise Problem("git_failed", "git没能给出改动：" + (done.stderr.strip().splitlines() or ["没有说明原因"])[0])
    return done.stdout


def changed_functions(repo, revision):
    """改动过的函数，逻辑多的在前，测试代码放最后。刚写好、还没git add的新文件也算。"""
    if revision.startswith("-"):
        raise Problem("usage", f"看不懂的版本：{revision}")
    top = Path(git(repo, "rev-parse", "--show-toplevel").strip())
    diff = git(top, "diff", "-U0", "--no-color", "--no-ext-diff", "--no-textconv", "--src-prefix=a/", "--dst-prefix=b/", revision, "--", "*.py")
    touched, name = {}, ""
    for line in diff.split("\n"):
        if line.startswith("+++ "):
            name = line[6:].rstrip("\t") if line.startswith("+++ b/") else ""
        elif line.startswith("@@") and name:
            start, size = re.search(r"\+(\d+)(?:,(\d+))?", line).groups()
            touched.setdefault(name, set()).update(range(int(start), int(start) + max(1, int(size or 1))))
    for name in git(top, "ls-files", "-z", "--others", "--exclude-standard", "--", "*.py").split("\0"):
        if name:
            touched[name] = None  # 整个文件都是新的
    rows = []
    for name, lines in touched.items():
        path = top / name
        if not path.is_file():
            continue
        try:
            listed = functions_in(read_source(path))
        except Problem:
            continue
        test = bool(re.search(r"(^|/)(tests?/|test_|conftest\.py)|_test\.py$", name))
        rows += [(test, -weight, name, path, entry) for entry, first, last, weight in listed if lines is None or lines & set(range(first, last + 1))]
    return [(path, entry, f"{name}::{entry}") for _, _, name, path, entry in sorted(rows, key=lambda r: r[:3])]


def named_function(target):
    name, _, entry = target.partition("::")
    path = Path(name).expanduser().resolve()
    listed = functions_in(read_source(path))
    if entry in {row[0] for row in listed}:
        return path, entry
    options = [f"{row[0]}（第{row[1]}行）" for row in sorted(listed, key=lambda r: -r[3])[:12]]
    why = f"{path.name}里没有{entry}。" if entry else "还要写明是哪个函数，写成“文件.py::函数”。"
    if not options:  # 语法错误之类，让引擎去说具体原因
        if entry:
            return path, entry
        why = f"{path.name}里没有找到函数，可能是空的，或者有语法错误。"
    raise Problem("no_function", why, functions=options)


# ---- 进度文件 ----

def save(path, data):
    packed = base64.b64encode(zlib.compress(json.dumps(data, ensure_ascii=False).encode("utf-8"))).decode("ascii")
    handle, temporary = tempfile.mkstemp(prefix=PREFIX, suffix=".tmp", dir=path.parent)
    with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as out:
        json.dump({"说明": WARNING, "data": packed}, out, ensure_ascii=False)
    os.replace(temporary, path)


def load(path):
    if not path.is_file():
        raise Problem("no_session", f"没有这份进度：{path}。可能已经停掉或清理了，重新开始就行。")
    try:
        return json.loads(zlib.decompress(base64.b64decode(json.loads(path.read_text(encoding="utf-8"))["data"])))
    except (ValueError, KeyError, TypeError, zlib.error, OSError) as error:
        raise Problem("bad_session", f"{path}不是这个Skill的进度文件，或者已经损坏。没有改动它。") from error


def new_session(wanted):
    if wanted:
        path = Path(wanted).expanduser().resolve()
        if path.exists():
            load(path)  # 不是自己的文件就报错，不覆盖
        if not path.parent.is_dir():
            raise Problem("usage", f"没有这个目录：{path.parent}")
        return path
    folder = Path(tempfile.gettempdir()).resolve()
    for old in folder.glob(PREFIX + "*"):  # 里面有用户的代码，放一天就清掉
        try:
            if time.time() - old.stat().st_mtime > 86400:
                old.unlink()
        except OSError:
            pass
    handle, name = tempfile.mkstemp(prefix=PREFIX, suffix=".json", dir=folder)
    os.close(handle)
    return Path(name)


# ---- 说成人话 ----

def told(view, busy):
    """一个结果写成一行。busy表示别的选项里有动作，这时没有动作的要说“直接”。"""
    steps, end = view["steps"], view["head"]
    if not steps and busy and view["kind"] in {"return", "raise"}:
        end = "直接" + end
    text = " → ".join([*steps, end])
    if view.get("changed"):
        text += "（" + "，".join(view["changed"]) + "）"
    if view.get("again"):
        second = told(view["again"], busy)
        text = f"两次都是：{text}" if second == text else f"第一次：{text}；第二次：{second}"
    return text


def defaults(source, entry, when):
    """没传、用了默认值的参数。引擎不写出来，不记得默认值的人没法答。"""
    node = ast.parse(source)
    for part in entry.split("."):
        node = [n for n in node.body if getattr(n, "name", "") == part][-1]
    args = node.args
    pairs = [*zip([*args.posonlyargs, *args.args][::-1], args.defaults[::-1], strict=False), *zip(args.kwonlyargs, args.kw_defaults, strict=True)]
    shown = " ".join(when)
    rows = [(a.lineno, a.col_offset, f"`{a.arg}={ast.unparse(d)}`") for a, d in pairs if d is not None and len(ast.unparse(d)) <= 40 and not re.search(rf"\b{a.arg}\b", shown)]
    return [text for _, _, text in sorted(rows)]


def moves(options):
    return any(v["steps"] or (v.get("again") or {}).get("steps") for v in options)


def shared_steps(options):
    """所有选项开头或结尾都有的一长段动作。单独写一次，差别才看得出来。返回(哪几步, 是不是在开头)。"""
    runs = [v["steps"] for v in options]
    if any(v.get("again") for v in options):
        return [], True
    head, tail, room = 0, 0, min(map(len, runs))
    while head < room and len({r[head] for r in runs}) == 1:
        head += 1
    while tail < room and len({r[-1 - tail] for r in runs}) == 1:
        tail += 1
    if max(head, tail) < 4:
        return [], True
    return (runs[0][:head], True) if head >= tail else (runs[0][-tail:], False)


def ask(engine, data):
    """现在该答的题。返回(引擎的题, 给人看的题)，没有题了就是(None, None)。"""
    deck, state = engine.Deck.load(data["deck"]), engine.Diagnosis(answers=data["answers"])
    raw = engine.next_question(deck, state)
    if raw is None:
        return None, None
    when = list(raw["conditions"])
    if usual := defaults(data["source"], data["entry"], when):
        when.append(DEFAULTS + "，".join(usual))
    busy = moves(raw["options"])
    same, first = shared_steps(raw["options"])
    views = raw["options"]
    if same:
        views = [{**v, "steps": ["（同一段）", *v["steps"][len(same):]] if first else [*v["steps"][:-len(same)], "（同一段）"]} for v in views]
    options = [{"letter": letter, "text": told(view, busy)} for letter, view in zip(LETTERS, views, strict=False)]
    options.append({"letter": LETTERS[len(options)], "text": "以上都不是"})
    note = lookalike(when, data["asked"])
    return raw, {"number": raw["number"], **({"note": note} if note else {}), "when": when, **({"shared": " → ".join(same)} if same else {}), "options": options}


def lookalike(when, asked):
    """和前面某题只差“连着调两次”时，先说一声，免得他以为出重了。只说情形，不说为什么再问。"""
    for row in reversed(asked):
        if set(when) ^ set(row["when"]) == {REPEAT}:
            return f"这题和第{row['number']}题的情形一样，" + ("只是连着多调一次，看看第二次有没有不同。" if REPEAT in when else "只是这次只调一次。")
    return ""


def question_text(data, question):
    lines = [f"**第{question['number']}题** {question.get('note', '')}遇到这种情况：", "", *("- " + w for w in question["when"])]
    lines += ["", f"`{data['entry']}`会怎样？", ""]
    if "shared" in question:
        lines += [f"选项里的“同一段”都是：{question['shared']}", ""]
    lines += [f"- {o['letter']}. {o['text']}" for o in question["options"]]
    return "\n".join([*lines, "", "答字母就行，拿不准可以说“说不准”。"])


def opening(data):
    where = data["name"].partition("::")[0]
    lines = [f"合并前猜一遍`{where}`里的`{data['entry']}`。凭印象答，不用翻代码。不想猜随时说停。"]
    if data["deck"]["inner"]:
        lines.append(f"`{data['entry']}`只是转手，真正干活的是`{data['deck']['inner']}`，问的是它里面的行为。")
    if QUIET.search(data["deck"]["function_text"]):
        lines.append("写日志、打点这类调用不列在选项里。")
    return "\n".join(lines)


def ending(engine, data):
    """结论。真实结果都来自开始时在本机运行这个函数。"""
    deck = engine.Deck.load(data["deck"])
    result = engine.verdict(deck, data["answers"])
    rows = data["asked"]
    wrong, unsure = [r for r in rows if r["said"] != UNSURE and not r["same"]], [r for r in rows if r["said"] == UNSURE]
    out = {"status": "done", "result": result["kind"], "file": data["file"], "function": data["entry"]}
    lines, others = [], []
    if result["kind"] == "gap":
        found = deck.variant(result["variant"])
        line = deck.origin_line + found["line"] - 1
        out.update(sure=result["firm"], line=line, you_thought=found["belief"], actually=found["fact"], diff=compare(deck.body(found["id"]), deck.body()))
        where = f"`{Path(data['file']).name}`第{line}行"
        lines += [f"差在{where}。" if result["firm"] else f"有地方记得和代码不一样，最可疑的是{where}。", "", f"- 你以为：{found['belief']}", f"- 实际：{found['fact']}", ""]
        lines += ["```diff", *out["diff"], "```", legend(out["diff"])]
        proof = [rows[n] for n in result["evidence"]][:2]
        others, wrong = [r for r in wrong if r not in proof], proof  # 依据给两题就够，其余只报题号
    elif result["kind"] == "aligned":
        right = len(rows) - len(wrong) - len(unsure)
        if wrong:
            lines.append(f"{len(rows)}题里有{right}题和代码一样，没看出固定记错了哪一行。不一样的在下面，看一眼再合并。")
        elif unsure:
            lines.append(f"答了的这几种情况，你想的都和代码一样。还有{len(unsure)}题说不准。")
        else:
            lines.append("问到的这几种情况，你想的都和代码一样。")
        lines.append("没问到的情况还不知道。")
    elif wrong:
        lines.append(f"{len(rows)}题里有{len(wrong)}题和实际不一样，还说不清差在哪一行。")
    else:
        lines.append(f"有{len(unsure)}题说不准，还不能说你记的和代码对得上。" if unsure else "题目不够，还说不清对不对得上。")
    for title, group in (("依据：" if result["kind"] == "gap" else "猜的和实际不一样的：", wrong), ("说不准的，实际是这样：", unsure)):
        if group:
            lines += ["", title]
            for row in group:
                lines += [f"- 第{row['number']}题，" + "；".join(w for w in row["when"] if not w.startswith(DEFAULTS))]
                lines += [f"  - 你猜：{row['said_text']}"] if row["said"] != UNSURE else []
                lines += [f"  - 实际：{row['real_text']}"]
    if others:
        lines += ["", "也和实际不一样的：第" + "、".join(str(r["number"]) for r in others) + "题。"]
    out["questions"] = [{"number": r["number"], "when": r["when"], "you_said": r["said_text"], "really": r["real_text"], "same": r["same"]} for r in rows]
    if hashlib.sha256(current(data).encode("utf-8")).hexdigest() != data["hash"]:
        out["stale"] = True
        lines += ["", "注意：出题之后文件又改过，上面说的是改之前的代码，行号可能对不上。"]
    return {**out, "say": "\n".join(lines)}


def legend(diff):
    signs = {row[:1] for row in diff} & {"+", "-"}
    if signs == {"+"}:
        return "加号是代码里有、你没算进去的。"
    return "减号是你以为有、代码里没有的。" if signs == {"-"} else "减号是你以为的写法，加号是现在的代码。"


def current(data):
    try:
        return read_source(Path(data["file"]))
    except Problem:
        return ""


def compare(mine, real):
    """只留改动处和前后两行。"""
    rows = [r for r in difflib.unified_diff(mine.split("\n"), real.split("\n"), lineterm="", n=2)][2:]
    return [r for r in rows if not r.startswith("@@")]


# ---- 四个动作 ----

def view(engine, data, session):
    """走到哪一步了：还有题就给题，没有就给结论。"""
    raw, question = ask(engine, data)
    if raw is None:
        return {**ending(engine, data), "session": str(session)}
    say = question_text(data, question)
    if not data["answers"]:
        say = opening(data) + "\n\n" + say
    return {"status": "question", "session": str(session), "function": data["entry"], "file": data["file"], "question": question, "say": say}


def start(engine, args):
    if (args.diff is None) == (args.target is None):
        raise Problem("usage", "写明一个函数（文件.py::函数），或者用--diff从改动里挑，二选一。")
    if args.diff is None:
        path, entry = named_function(args.target)
        found = [(path, entry, f"{path.name}::{entry}")]
    else:
        found = changed_functions(args.repo, args.diff)
        if not found:
            raise Problem("no_change", f"和{args.diff}相比，没有改动过的Python函数。")
    session, skipped = new_session(args.session) if args.session else None, []
    for path, entry, name in found[:TRIES]:
        try:
            source = read_source(path)
            deck = asyncio.run(engine.build_deck(source, entry))
        except engine.NotAskable as error:
            skipped.append({"function": name, "why": error.text("zh")})
        except Exception as error:  # 引擎自己出错也不能让调用的人看一堆报错
            skipped.append({"function": name, "why": f"引擎出错了（{type(error).__name__}：{error}）。"})
        else:
            break
    else:
        return {"status": "cannot_ask", "skipped": skipped, "say": "\n".join(["这次问不了，没有核对。", *(f"- `{s['function']}`：{s['why']}" for s in skipped)])}
    session = session or new_session(None)
    data = {"file": path.as_posix(), "entry": entry, "name": name, "source": source, "hash": hashlib.sha256(source.encode("utf-8")).hexdigest(), "deck": deck.dump(), "answers": [], "asked": []}
    save(session, data)
    out = view(engine, data, session)
    tried = {name, *(s["function"] for s in skipped)}
    rest = [n for _, _, n in found if n not in tried]
    return {**out, **({"skipped": skipped} if skipped else {}), **({"also_changed": rest} if rest else {})}


def understand(text, count):
    """把他的话认成一个选择。返回(第几个选项或UNSURE或NONE, 有没有把握)，认不出就返回None。"""
    text = unicodedata.normalize("NFKC", text).strip().strip("。.!,、\"'“”()").strip()
    if text.lower() in UNSURE_WORDS:
        return UNSURE, True
    sure = not text.endswith("?")
    text = text.rstrip("? ")
    if text.lower() in NONE_WORDS:
        return NONE, sure
    text = re.sub(r"^(我?选|答案?是?)\s*", "", text).upper()
    if len(text) != 1 or text not in LETTERS[: count + 1]:
        return None
    at = LETTERS.index(text)
    return (NONE if at == count else at), sure


def answer(engine, args):
    session = Path(args.session).expanduser().resolve()
    data = opened(engine, session)
    raw, question = ask(engine, data)
    if raw is None:
        raise Problem("finished", "已经答完了，用status可以再看一遍结论。")
    if args.question is not None and args.question != raw["number"]:
        raise Problem("wrong_question", f"现在该答第{raw['number']}题，这个回答标的是第{args.question}题，没有记下。", question=question)
    known = understand(args.choice, len(raw["options"]))
    if known is None:
        letters = "、".join(o["letter"] for o in question["options"])
        raise Problem("bad_choice", f"没看懂“{args.choice}”，没有记下。可以答{letters}，或者“说不准”。", question=question)
    picked, sure = known
    texts = {v["id"]: told(v, moves(raw["options"])) for v in raw["options"]}  # 存全文，结论单独看也要看得懂
    choice = raw["options"][picked]["id"] if isinstance(picked, int) else picked
    deck, state = engine.Deck.load(data["deck"]), engine.Diagnosis(answers=data["answers"])
    engine.submit(deck, state, raw["scenario"], choice, sure)
    real = deck.scenarios[raw["scenario"]]["base"]
    data["answers"] = state.answers
    data["asked"].append({
        "number": raw["number"], "when": question["when"], "said": choice, "same": choice == real, "real_text": texts[real],
        "said_text": {UNSURE: "说不准", NONE: "以上都不是"}.get(choice) or texts[choice],
    })
    save(session, data)
    return view(engine, data, session)


def opened(engine, session):
    data = load(session)
    if data["deck"]["version"] != engine.Deck.version:
        raise Problem("bad_session", "这份进度是另一个版本存的，接不上，重新开始就行。")
    return data


def status(engine, args):
    session = Path(args.session).expanduser().resolve()
    data = opened(engine, session)
    return {**view(engine, data, session), "answered": len(data["answers"])}


def stop(engine, args):
    session = Path(args.session).expanduser().resolve()
    done = len(load(session)["answers"])  # 先确认是自己的文件，再删
    session.unlink()
    return {"status": "stopped", "answered": done, "say": "好，不猜了。"}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Problem("usage", f"命令写得不对：{message}")


def build_parser():
    parser = Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="action", required=True)
    one = commands.add_parser("start", help="开始，返回第一题")
    one.add_argument("target", nargs="?", help="文件.py::函数，类里的方法写成 文件.py::类名.方法名")
    one.add_argument("--diff", nargs="?", const="HEAD", metavar="版本", help="从改动过的函数里挑一个，默认和HEAD比")
    one.add_argument("--repo", default=".", help="和--diff一起用，仓库在哪里，默认当前目录")
    one.add_argument("--session", help="进度存到哪个文件，默认放系统临时目录")
    two = commands.add_parser("answer", help="回答一题")
    two.add_argument("choice", help="选项字母，或者“说不准”。没把握就在字母后面加问号")
    two.add_argument("--question", type=int, help="答的是第几题，对不上就不记，防止重复提交")
    two.add_argument("--session", required=True)
    for name, text in (("status", "看进度"), ("stop", "不猜了，删掉进度文件")):
        commands.add_parser(name, help=text).add_argument("--session", required=True)
    return parser


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        args = build_parser().parse_args(argv)
        out = {"start": start, "answer": answer, "status": status, "stop": stop}[args.action](load_engine(), args)
    except Problem as error:
        out = {"status": "error", "code": error.code, "say": error.text, **error.more}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 2 if out["status"] == "error" else 0


if __name__ == "__main__":
    raise SystemExit(main())
