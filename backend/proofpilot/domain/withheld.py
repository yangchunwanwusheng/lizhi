"""他收回的话，别处又引了它，也不能照样给出去。

一条内容停用、撤回或改过以后，那一条本身由案卷拿掉。这里管的是引用它的句子，比如面试官上一问里的“你说先压到七千并发，这个数怎么定的”。
分两档认：
- 隔得远、说不清来历的，只认那一条独有的一段：中文连续六个字，英文连续四个词，别的有效回答、材料和在它之前的题面里都没有。
- 紧跟着那一答问的，或者记录里写明引了它的，门槛放低：“你说……”那一句整句盖；没这么说的，中文连续三个字、一个数字、一个英文词撞上它独有的就盖。
正文已经清空的，靠当时留下的片段摘要认，摘要还原不出原文。
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from hashlib import blake2s
from typing import NamedTuple

COVER = "（这一句引了他收回的话，略去）"
_TOKEN = re.compile(r"[一-鿿]|[a-z0-9_]+(?:['.-][a-z0-9_]+)*")
_PART = re.compile(r"[^。！？!?；;\n]*[。！？!?；;\n]+|[^。！？!?；;\n]+$")
_LABEL = re.compile(r"\s*(?:[-*#>]+\s*)?(?:[^：:，,。\s]{1,12}[：:])?\s*")
_ENOUGH = 12  # 一个汉字记2，一个英文词或数字记3
# “你说说看”“你讲一下”是请他开口，不是引他的话
_SAYS = re.compile(r"你(?:刚才|刚刚|前面|之前|上面|一开始|也|还|又|自己|都)*(?:说(?!说|一下|一说|明|清|到底|是|出)|讲(?!讲|一下|一讲|清|解|出)|提到|提过)|(?:前面|刚才|刚刚|之前|上面)(?:你)?(?:说|讲|提)(?:的|到|过)?"
                   r"|\byou(?:'ve|’ve| have| had| just| also| earlier)* (?:said|say|mentioned|told|described|brought up)\b", re.I)
_HANZI = re.compile(r"[一-鿿]{3,}")
_WORD = re.compile(r"[a-z0-9_]+(?:['.-][a-z0-9_]+)*")
_NAME = re.compile(r"[A-Za-z]\w*_\w+|[a-z]+[A-Z]\w*")
_DEFINES = re.compile(r"\b(?:def|class|func|function|fn|struct|interface)\s+(?:\([^)]*\)\s*)?(\w+)")  # 代码里起的名字，一个就认得出是哪段
_PLAIN = set("的了是在我你他她它们这那就都也还和跟与及或但要会能可以有没不很到把被让给用做当时候么什怎为哪几个一二两吗呢吧啊呀嘛说想看来去上下里过得地着先再又才只对如果因所然后之前些种样点")
_COMMON = set("a an the and or but if so of in on at to for from by with without as is are was were be been being am do does did done have has had not no yes it its this that these those there here "
              "i i'm i've i'd me my we we'd our us you your he she they them their what which who when where why how than then too very just also only all any some more most one can could would should will may might "
              "about after before into over out up down because while use used using get got make made like well".split())


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall((text or "").lower())


def runs(text: str) -> set[tuple[str, ...]]:
    """每个字起头、刚好够长的一段。标点和空白不算在内。"""
    words = _tokens(text)
    sizes, out, end, size = [2 if "一" <= w[0] <= "鿿" else 3 for w in words], set(), 0, 0
    for start in range(len(words)):
        while end < len(words) and size < _ENOUGH:
            size += sizes[end]
            end += 1
        if size < _ENOUGH:
            break
        out.add(tuple(words[start:end]))
        size -= sizes[start]
    return out


def bits(text: str) -> set[str]:
    """有来源关系时用的细一档：连续三个字、一个数字、一个英文词。全是虚字的不算。"""
    text = (text or "").lower()
    out = {part[i:i + 3] for part in _HANZI.findall(text) for i in range(len(part) - 2) if not _PLAIN.issuperset(part[i:i + 3])}
    return out | {w for w in _WORD.findall(text) if w not in _COMMON and (len(w) > 1 or w.isdigit())}


def names(text: str) -> set[str]:
    return {w.lower() for w in _NAME.findall(text or "")}


def _defined(code: str) -> set[str]:
    """这段代码自己定义的函数和类。user_id这类到处都有的名字不算。"""
    return names(" ".join(_DEFINES.findall(code)))


def mark(piece) -> str:
    """一段的短摘要。只用来比对，还原不出原文。"""
    return blake2s((piece if isinstance(piece, str) else "\x1f".join(piece)).encode(), digest_size=4).hexdigest()


def marks(text: str, earlier: dict | None = None) -> dict:
    """正文要清掉或换掉时留下的摘要。和更早留下的并在一起。"""
    found = {"whole": [mark(text.strip())], "runs": map(mark, runs(text)), "bits": map(mark, bits(text))}
    return {key: sorted({*(earlier or {}).get(key, ()), *value}) for key, value in found.items()}


class Taken(NamedTuple):
    """一条不算数了的内容。before是在它之前已经出现过的题面，那些字不是他带来的；was是清掉正文时留下的摘要。"""

    text: str
    before: str = ""
    id: str = ""
    was: dict = {}  # noqa: RUF012
    code: bool = False


class Asked(NamedTuple):
    """面试官的一问，和它的来历。refs是记录里写明引了的，after是它紧跟着的那一答。"""

    text: str
    refs: frozenset = frozenset()
    after: str = ""


@dataclass(frozen=True)
class Veil:
    """盖住引用了收回的话的那些句子。空的什么也不改。"""

    quoted: frozenset = frozenset()  # 独有的长片段
    names: frozenset = frozenset()  # 收回的代码里起的名字
    hashed: frozenset = frozenset()  # 正文已经清空的，只剩长片段的摘要
    lines: dict = field(default_factory=dict)  # 按来历认出来的整句，各带上撞上的是哪几处

    def __repr__(self) -> str:
        """准备好的回答要比对案卷变没变，写成与先后次序无关的一串。"""
        return f"Veil({mark(json.dumps([sorted(map(list, self.quoted)), sorted(self.names), sorted(self.hashed), sorted((k, sorted(v)) for k, v in self.lines.items())]))})"

    def __bool__(self) -> bool:
        return bool(self.quoted or self.names or self.hashed or self.lines)

    def __or__(self, other: Veil) -> Veil:
        return Veil(self.quoted | other.quoted, self.names | other.names, self.hashed | other.hashed, {**self.lines, **other.lines})

    def without(self, text: str) -> Veil:
        """他这会儿又自己说了一遍，就不算收回的话。"""
        if not self or not text:
            return self
        said, small = runs(text), bits(text)
        again = small | {mark(b) for b in small}
        return Veil(self.quoted - said, self.names - names(text), self.hashed - {mark(r) for r in said} if self.hashed else self.hashed,
                    {line: hit for line, hit in self.lines.items() if not hit or not hit <= again})

    def quotes(self, text: str) -> bool:
        if not self or not text:
            return False
        if self.quoted or self.hashed:
            found = runs(text)
            if not found.isdisjoint(self.quoted) or self.hashed and any(mark(r) in self.hashed for r in found):
                return True
        if self.names and not self.names.isdisjoint(names(text)):
            return True
        return any(line in text or self._piece(text.strip(), line, hit) for line, hit in self.lines.items())

    @staticmethod
    def _piece(text: str, line: str, hit) -> bool:
        """那一句去掉接话、截短以后剩下的一截，里头还带着他的话。"""
        if len(text) < 6 or text not in line:
            return False
        small = bits(text)
        return bool(_SAYS.search(text)) or not small.isdisjoint(hit) or any(mark(b) in hit for b in small)

    def __call__(self, value):
        """字符串按句盖，字典和列表逐项往里走，别的原样返回。"""
        if not self:
            return value
        if isinstance(value, dict):
            return {key: self(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return type(value)(self(item) for item in value)
        return self._line(value) if isinstance(value, str) and self.quotes(value) else value

    def _parts(self, text: str) -> list[tuple[str, bool]]:
        parts = _PART.findall(text)
        hit = [self.quotes(part) for part in parts]
        for i in range(len(parts) - 1):
            if not hit[i] and not hit[i + 1] and self.quotes(parts[i] + parts[i + 1]):
                hit[i] = hit[i + 1] = True
        return list(zip(parts, hit, strict=True))

    def _line(self, text: str) -> str:
        if text[:1] in "{[":  # 材料里有整段的JSON，句子要在里面盖，不能把括号一起盖掉
            try:
                return json.dumps(self(json.loads(text)), ensure_ascii=False)
            except ValueError:
                pass
        parts = self._parts(text)
        if not any(covered for _, covered in parts):
            return COVER
        out = []
        for part, covered in parts:
            if not covered:
                out.append(part)
                continue
            label = _LABEL.match(part).group()
            out.append((label if not self.quotes(label) else "") + (COVER if not out or not out[-1].endswith(COVER) else "") + ("\n" if part.endswith("\n") else ""))
        return "".join(out)

    def clean(self, text: str) -> str:
        """要念出来的题面不能带占位的话，直接去掉那一句。剩下的不成一问，就算没有这道题。"""
        if not self.quotes(text):
            return text
        left = "".join(part for part, covered in self._parts(text) if not covered).strip()
        return left if left.endswith(("？", "?")) and len(left) >= 6 else ""


def veil(taken: Iterable, allowed: Iterable[str], asked: Iterable[Asked] = ()) -> Veil:
    """taken是不算数了的内容，allowed是仍然有效的话和材料，asked是说得清来历的题面。"""
    taken = [Taken(*row) for row in taken]
    taken = [t for t in taken if t.text.strip() or t.was]
    if not taken:
        return Veil()
    allowed = "\n".join(allowed)
    fine, known = runs(allowed), names(allowed)
    quoted, called, hashed, rows = set(), set(), set(), {}
    for t in taken:
        if t.code:
            # 代码里“if x is None return”这样的片段到处都有，只认整行、注释和它自己起的名字。
            called |= _defined(t.text)
            quoted |= {r for r in runs(t.text) if any("一" <= w[0] <= "鿿" for w in r)}
            rows.update({line: frozenset() for one in t.text.splitlines() if len(_tokens(line := one.strip())) > 3 and line not in allowed})
            continue
        quoted |= runs(t.text) - runs(t.before)
        if t.was:
            hashed |= set(t.was.get("runs", ())) - {mark(r) for r in runs(t.before)}
    if hashed:
        hashed -= {mark(r) for r in fine}
    return Veil(frozenset(quoted - fine), frozenset(called - known), frozenset(hashed), {**rows, **_near(taken, bits(allowed), asked)})


def _near(taken: list[Taken], fine: set[str], asked: Iterable[Asked]) -> dict[str, frozenset]:
    """说得清来历的题面里，哪几句要整句盖。"""
    by_id: dict[str, list[Taken]] = {}
    for t in taken:
        by_id.setdefault(t.id, []).append(t)
    own: dict[str, set[str]] = {}
    lines: dict[str, frozenset] = {}
    for one in asked:
        for key in {*one.refs, one.after} & by_id.keys() - {""}:
            if key not in own:
                before = bits("\n".join(t.before for t in by_id[key]))
                own[key] = set().union(*(bits(t.text) for t in by_id[key])) - before - fine
                own[key] |= {h for t in by_id[key] for h in t.was.get("bits", ())} - {mark(b) for b in before | fine}
            for part in _PART.findall(one.text or ""):
                small = bits(part)
                hit = {b for b in small if b in own[key] or mark(b) in own[key]}
                # “你说……”没写明引的是谁，紧跟着谁就算谁的。引的明明是另一条有效的，不动。
                if part.strip() and (hit or key == one.after and _SAYS.search(part) and small.isdisjoint(fine)):
                    lines[part.strip()] = lines.get(part.strip(), frozenset()) | hit
    return lines
