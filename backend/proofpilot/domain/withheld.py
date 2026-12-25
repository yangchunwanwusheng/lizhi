"""他收回的话，别处又引了它，也不能照样给出去。

一答停用、撤回或改过以后，那一答本身由案卷拿掉。这里管的是引用它的句子，比如面试官上一问里的“你说先压到七千并发，这个数怎么定的”。
只认那一答独有的一段：中文连续六个字，英文连续四个词，别的有效回答、材料和在它之前的题面里都没有。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

COVER = "（这一句引了他收回的话，略去）"
_TOKEN = re.compile(r"[一-鿿]|[a-z0-9_]+(?:['.-][a-z0-9_]+)*")
_PART = re.compile(r"[^。！？!?；;\n]*[。！？!?；;\n]+|[^。！？!?；;\n]+$")
_LABEL = re.compile(r"\s*(?:[-*#>]+\s*)?(?:[^：:，,。\s]{1,12}[：:])?\s*")
_ENOUGH = 12  # 一个汉字记2，一个英文词或数字记3


def runs(text: str) -> set[tuple[str, ...]]:
    """每个字起头、刚好够长的一段。标点和空白不算在内。"""
    words = _TOKEN.findall((text or "").lower())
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


@dataclass(frozen=True)
class Veil:
    """盖住引用了收回的话的那些句子。空的什么也不改。"""

    quoted: tuple[tuple[str, ...], ...] = ()

    def without(self, text: str) -> Veil:
        """他这会儿又自己说了一遍，就不算收回的话。"""
        return Veil(tuple(sorted(set(self.quoted) - runs(text)))) if self.quoted and text else self

    def quotes(self, text: str) -> bool:
        return bool(self.quoted) and not runs(text).isdisjoint(self.quoted)

    def __call__(self, value):
        """字符串按句盖，字典和列表逐项往里走，别的原样返回。"""
        if not self.quoted:
            return value
        if isinstance(value, dict):
            return {key: self(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return type(value)(self(item) for item in value)
        return self._line(value) if isinstance(value, str) and self.quotes(value) else value

    def _line(self, text: str) -> str:
        if text[:1] in "{[":  # 材料里有整段的JSON，句子要在里面盖，不能把括号一起盖掉
            try:
                return json.dumps(self(json.loads(text)), ensure_ascii=False)
            except ValueError:
                pass
        parts = _PART.findall(text)
        hit = [self.quotes(part) for part in parts]
        for i in range(len(parts) - 1):
            if not hit[i] and not hit[i + 1] and self.quotes(parts[i] + parts[i + 1]):
                hit[i] = hit[i + 1] = True
        if not any(hit):
            return COVER
        out = []
        for part, covered in zip(parts, hit, strict=True):
            if not covered:
                out.append(part)
                continue
            label = _LABEL.match(part).group()
            out.append((label if not self.quotes(label) else "") + (COVER if not out or not out[-1].endswith(COVER) else "") + ("\n" if part.endswith("\n") else ""))
        return "".join(out)


def veil(taken, allowed) -> Veil:
    """taken是收回的原话，各带上在它之前已经出现过的题面；allowed是仍然有效的话和材料。"""
    taken = [(runs(text), before) for text, before in taken]
    if not any(found for found, _ in taken):
        return Veil()
    own = set().union(*(found - runs(before) for found, before in taken))
    for text in allowed:
        own -= runs(text)
    return Veil(tuple(sorted(own)))
