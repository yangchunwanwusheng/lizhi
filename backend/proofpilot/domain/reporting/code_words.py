"""讲评里提到的代码，必须在源码、改动、题面或本人原话里找得到。找不到的一句都不能上屏。"""

from __future__ import annotations

import keyword
import re

_NAME = r"[A-Za-z_][A-Za-z0-9_]*"
# 中文之间夹着的一段英文、数字和符号。反引号单独处理。
_RUN = re.compile(r"[\x21-\x7e](?:[\x20-\x7e]*[\x21-\x7e])?")
_WORDS = {word.lower() for word in keyword.kwlist} | {"true", "false", "null", "undefined", "let", "const", "function", "new"}
_LITERAL = r"(?:-?\d+(?:\.\d+)?|True|False|None|true|false|null|'[^']*'|\"[^\"]*\")"
_ASSIGN = re.compile(rf"({_NAME})\s*=\s*{_LITERAL}")
_CALL = re.compile(rf"({_NAME}(?:\.{_NAME})*)\(((?:\s*(?:{_NAME}\s*=\s*)?{_LITERAL}\s*,?)*)\)")
# 复杂度记号和常见的技术名字长得像代码，其实是名词。
_NOUN = re.compile(r"\b[A-Za-z]\w*\s*[<>]=?\s*\d+(?:\.\d+)?\s*(?:ms|s|%|[KMG]B|QPS)\b|[OΘ]\([^()]*(?:\([^()]*\))?[^()]*\)|(?:[A-Z][A-Za-z]*\.)?(?:Node|Vue|Next|React|Express|Three)\.js|\d+(?:\.\d+)+|e\.g\.|i\.e\.", re.I)
# 源码题里举的例子：给参数起一个值，或者“比如”后面跟一个词。数字是让他试边界，不在此列。
_GIVEN = re.compile(rf"({_NAME})\s*(?:是|为|传入?|取|设为|设成|等于|=)\s*['\"“‘]?([A-Za-z]\w*)")
_SUCH = re.compile(r"(?:比如|例如|譬如|像)\s*['\"“‘]?([A-Za-z]\w*)|['\"“‘]([A-Za-z]\w*)['\"”’]")
_BREAK = re.compile(r"(?<=[。！？；\n])")


def _tight(text: str) -> str:
    """空白多少不算写得不一样：符号两边的空格去掉，单词之间只留一个。"""
    text = re.sub(r"\s+", " ", text)
    return re.sub(r"(?<![A-Za-z0-9_]) | (?![A-Za-z0-9_])", "", text)


class Sources:
    """这道题能拿来对照的全部原文。"""

    def __init__(self, *texts: str, code: bool = False):
        self.code = code  # 有题面源码时，自己编的输入也要核对
        joined = "\n".join(t for t in texts if t)
        # 改动文件每行开头的加减号不是代码的一部分。
        self.text = _tight(joined + "\n" + re.sub(r"(?m)^[+\- ]", "", joined))
        self.names = set(re.findall(_NAME, joined))

    def has(self, piece: str) -> bool:
        piece = _tight(piece.strip())
        head = r"(?<![A-Za-z0-9_])" if re.match(r"\w", piece) else ""
        tail = r"(?![A-Za-z0-9_])" if re.search(r"\w$", piece) else ""
        return bool(piece) and bool(re.search(head + re.escape(piece) + tail, self.text))

    def _input(self, piece: str) -> bool:
        """拿源码里已有的名字换一个具体的值，是在举输入，不是编代码。"""
        if found := _ASSIGN.fullmatch(piece.strip()):
            return found[1] in self.names
        if found := _CALL.fullmatch(piece.strip()):
            return {*found[1].split("."), *re.findall(rf"({_NAME})\s*=", found[2])} <= self.names
        return False

    def allows(self, piece: str) -> bool:
        return self.has(piece) or self._input(piece)


def _is_code(piece: str, names: set[str]) -> bool:
    bare = _NOUN.sub("", piece)
    words = re.findall(_NAME, bare)
    if not words:
        return False
    if re.search(r"[A-Za-z0-9]_|_[A-Za-z0-9]", bare) or re.search(rf"{_NAME}\s*\(|(?<![A-Za-z]){_NAME}\.{_NAME}", bare):
        return True
    if any(word[0].islower() for word in words) and re.search(r"[=!<>+\-*/%]=|(?<![-=])[<>](?!-)|(?<![<>=!-])=(?![=>])|\w\[[^\]]*\]", bare):
        return True
    # 只由单词组成的条件，像not tries：既有关键字，又有源码里的名字。
    return len(words) > 1 and any(w in _WORDS for w in words) and any(w in names and w not in _WORDS for w in words)


def _pieces(text: str):
    """逐段取出夹在中文里的英文。反引号里的一律当代码。"""
    for quoted in re.findall(r"`([^`]+)`", text):
        yield quoted, True
    for run in _RUN.findall(re.sub(r"`[^`]+`", "，", text)):
        # 逗号、分号隔开的是并列的几样，括号里的逗号除外。
        for piece in re.split(r"[;；]|,(?![^(]*\))|(?<=\w)[.:](?=\s|$)", run):
            piece = piece.strip(" .,:;?!\"'")
            while piece.endswith(")") and piece.count(")") > piece.count("("):
                piece = piece[:-1]
            while piece.startswith("(") and piece.count("(") > piece.count(")"):
                piece = piece[1:]
            if piece:
                yield piece, False


def invented(text: str, sources: Sources) -> list[str]:
    """列出像代码、却在依据和原话里都找不到的写法。源码题里凭空举的输入也算：它会不会真的走到那一步，谁都没核对过。"""
    found = []
    if sources.code:
        known = sources.names | _WORDS | {"True", "False", "None"}
        found += [m[0] for m in _GIVEN.finditer(text or "") if m[1] in sources.names and m[2] not in known]
        found += [m[1] or m[2] for m in _SUCH.finditer(text or "") if (m[1] or m[2]) not in known]
    for piece, quoted in _pieces(text or ""):
        if (quoted and re.search(_NAME, piece) or _is_code(piece, sources.names)) and not sources.allows(piece):
            # 整段对不上时，夹杂的普通英文不算错。逐词拆开都在、又没有运算符，才放过。
            found.append(piece)
    return list(dict.fromkeys(found))


def keep_real(text: str, sources: Sources) -> str:
    """去掉带假代码的那一句，其余原样留下。"""
    if not invented(text, sources):
        return text
    return "".join(part for part in _BREAK.split(text) if not invented(part, sources)).strip()
