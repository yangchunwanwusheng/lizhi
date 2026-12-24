"""工具这一侧的共同入口：核对参数、读源码、起中间进程，把结果整理成字典。

不依赖openjiuwen，可以单独测试。不管出什么问题都返回字典，不把异常抛给智能体。
"""

from __future__ import annotations

import asyncio
import io
import json
import re
import textwrap
import threading
import tokenize
from collections import OrderedDict
from pathlib import Path

from . import child

WORKER = Path(__file__).resolve().with_name("worker.py")
SECONDS = 75.0
MOST_SOURCE, MOST_OUTPUT, MOST_TEXT = 200_000, 8_000_000, 2_000
MOST_EXAMPLES, MOST_ANSWERS, MOST_QUIZZES = 4, 7, 8
_ROOM = threading.BoundedSemaphore(2)  # 同时最多核验两件事，免得把机器拖慢

TEXT = {
    "zh": {
        "unclear": "说不准", "no_code": "请给code（源码）或file_path（.py文件的绝对路径）。", "both": "code和file_path只能给一个。",
        "type": "{name}的格式不对，应该是{want}。", "text": "文字", "list": "列表", "objects": "由对象组成的列表", "long": "{name}太长了，最多{most}个字符。", "many": "{name}最多{most}个。",
        "need": "请给{name}。", "relative": "file_path要写绝对路径。", "file": "读不到这个文件，或者它不是.py文件：{path}", "big": "源码超过{most}个字符。只给要看的那个函数和它用到的部分。",
        "encoding": "这个文件的编码读不出来。", "quiz": "接着答题要带上quiz_id。", "slow": "运行太久，已经停下，没有得到结果。换一个更短的函数试试。",
        "failed": "没有跑成，这次不能下结论。", "missing": "找不到可用的Python 3.11或更新的版本，没有运行。",
    },
    "en": {
        "unclear": "cannot tell", "no_code": "Give code (the source) or file_path (absolute path of a .py file).", "both": "Give either code or file_path, not both.",
        "type": "{name} has the wrong type; it should be {want}.", "text": "text", "list": "a list", "objects": "a list of objects", "long": "{name} is too long; at most {most} characters.", "many": "At most {most} items in {name}.",
        "need": "{name} is required.", "relative": "file_path must be absolute.", "file": "Cannot read this file, or it is not a .py file: {path}", "big": "The source is over {most} characters. Give only the function and what it uses.",
        "encoding": "The encoding of this file cannot be read.", "quiz": "quiz_id is required to continue a quiz.", "slow": "It ran too long and was stopped, so there is no result. Try a shorter function.",
        "failed": "It could not be run, so there is no verdict.", "missing": "No usable Python 3.11 or newer was found, so nothing was run.",
    },
}


class Refused(ValueError):
    """参数不对，原话退回去。"""


class Desk:
    """一个工具实例用一个。只记着问过的题，丢了可以重算。"""

    def __init__(self) -> None:
        self._quizzes: OrderedDict[str, dict] = OrderedDict()

    async def claim(self, inputs: dict) -> dict:
        return await _guarded(self._claim, inputs)

    async def predict(self, inputs: dict) -> dict:
        return await _guarded(self._predict, inputs)

    async def decide(self, inputs: dict) -> dict:
        return await _guarded(self._decide, inputs)

    async def _claim(self, given: dict, lang: str) -> dict:
        said = _text(given, "claim", lang, needed=True)
        ask = {
            "source": _source(given, lang), "function": _text(given, "function", lang), "when": _text(given, "when", lang) or "True",
            "expect": _text(given, "expect", lang), "examples": _items(given, "examples", dict, MOST_EXAMPLES, lang),
        }
        got = await _run("claim", ask, lang)
        if "stuck" in got:
            got = {"verdict": "unclear", "verdict_text": TEXT[lang]["unclear"], "summary": got["stuck"]}
        return {"success": True, "claim": said, **got}

    async def _predict(self, given: dict, lang: str) -> dict:
        quiz, answers = _text(given, "quiz_id", lang), _items(given, "answers", str, MOST_ANSWERS, lang)
        if answers and not quiz:
            raise Refused(TEXT[lang]["quiz"])
        ask = {"source": _source(given, lang), "function": _text(given, "function", lang), "answers": answers, "quiz_id": quiz, "deck": self._quizzes.get(quiz)}
        got = await _run("predict", ask, lang)
        if "stuck" in got:
            return {"success": False, "error": got["stuck"]}
        self._quizzes[got["quiz_id"]] = got.pop("deck")  # 里面有标准答案，不能返回给智能体
        self._quizzes.move_to_end(got["quiz_id"])
        while len(self._quizzes) > MOST_QUIZZES:
            self._quizzes.popitem(last=False)
        return {"success": True, **got}

    async def _decide(self, given: dict, lang: str) -> dict:
        ask = {"source": _source(given, lang), "function": _text(given, "function", lang), **{k: _text(given, k, lang, needed=True) for k in ("rule_a", "rule_b")}}
        got = await _run("decide", ask, lang)
        return {"success": True, **({"fits": "unclear", "summary": got["stuck"]} if "stuck" in got else got)}


async def _guarded(job, inputs) -> dict:
    given = inputs if isinstance(inputs, dict) else {}
    lang = "en" if str(given.get("lang") or "").lower().startswith("en") else "zh"
    try:
        return await job(given, lang)
    except Refused as error:
        return {"success": False, "error": str(error)}
    except child.ChildFailed as error:
        return {"success": False, "error": TEXT[lang]["missing" if error.why == "missing" else "failed"]}
    except Exception as error:  # noqa: BLE001 工具边界，出什么错都要说明白，不能让智能体以为跑过了
        return {"success": False, "error": f"{TEXT[lang]['failed']}（{type(error).__name__}）"}


async def _run(action: str, ask: dict, lang: str) -> dict:
    job = child.Child(WORKER, seconds=SECONDS, most=MOST_OUTPUT, leader=True)
    payload = json.dumps({"action": action, "lang": lang, **ask}).encode("ascii")

    def queued() -> tuple[int, bytes]:
        with _ROOM:
            return job.run(payload)

    try:
        code, raw = await asyncio.to_thread(queued)
    except asyncio.CancelledError:
        job.stop()
        raise
    except child.ChildFailed as error:
        if error.why == "timeout":
            return {"stuck": TEXT[lang]["slow"]}
        raise
    if code or not raw:
        raise child.ChildFailed("crashed")
    got = json.loads(raw)
    if "error" in got:
        raise Refused(got["error"])
    return got


def _text(given: dict, name: str, lang: str, needed: bool = False) -> str:
    value, say = given.get(name), TEXT[lang]
    if value is None or value == "":
        if needed:
            raise Refused(say["need"].format(name=name))
        return ""
    if not isinstance(value, str):
        value = str(value) if isinstance(value, bool) else value  # when写成了true
        if not isinstance(value, str):
            raise Refused(say["type"].format(name=name, want=say["text"]))
    if len(value) > MOST_TEXT:
        raise Refused(say["long"].format(name=name, most=MOST_TEXT))
    return value.strip()


def _items(given: dict, name: str, kind: type, most: int, lang: str) -> list:
    """模型常把列表写成一段JSON文字，认得出来就照列表用。"""
    value, say = given.get(name), TEXT[lang]
    if isinstance(value, str) and value.strip()[:1] in {"[", "{"}:
        try:
            value = json.loads(value)
        except (ValueError, RecursionError):
            pass
    if value is None or value == "":
        return []
    value = [value] if isinstance(value, kind) else value
    if not isinstance(value, list) or not all(isinstance(v, kind) for v in value):
        raise Refused(say["type"].format(name=name, want=say["objects" if kind is dict else "list"]))
    if len(value) > most:
        raise Refused(say["many"].format(name=name, most=most))
    return value


def _source(given: dict, lang: str) -> str:
    code, path, say = given.get("code"), given.get("file_path"), TEXT[lang]
    if code and path:
        raise Refused(say["both"])
    for name, value in (("code", code), ("file_path", path)):
        if value and not isinstance(value, str):
            raise Refused(say["type"].format(name=name, want=say["text"]))
    if path:
        code = _file(path, say)
    elif code:
        fenced = re.fullmatch(r"\s*```[\w+-]*[^\S\n]*\n(.*?)\n?\s*```\s*", code, re.DOTALL)
        code = textwrap.dedent(fenced[1] if fenced else code)
    if not code or not code.strip():
        raise Refused(say["no_code"])
    if len(code) > MOST_SOURCE:
        raise Refused(say["big"].format(most=MOST_SOURCE))
    return code


def _file(name: str, say: dict) -> str:
    path = Path(name)
    if not path.is_absolute():
        raise Refused(say["relative"])
    try:
        if path.suffix.lower() != ".py" or not path.is_file():
            raise Refused(say["file"].format(path=name[:200]))
        with path.open("rb") as file:
            raw = file.read(MOST_SOURCE * 4 + 1)
    except (OSError, ValueError) as error:
        if isinstance(error, Refused):
            raise
        raise Refused(say["file"].format(path=name[:200])) from error
    if len(raw) > MOST_SOURCE * 4:
        raise Refused(say["big"].format(most=MOST_SOURCE))
    try:
        encoding = tokenize.detect_encoding(io.BytesIO(raw).readline)[0]
        return raw.decode(encoding).replace("\r\n", "\n")
    except (SyntaxError, UnicodeDecodeError, LookupError) as error:
        raise Refused(say["encoding"]) from error
