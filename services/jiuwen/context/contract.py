"""案卷清单的格式。不依赖框架，后端的契约测试也能直接读。"""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Mark(BaseModel):
    """一段材料的登记：必读还是可选，属于哪个项目，来自哪一轮。"""

    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=64)
    need: Literal["must", "may"] = "must"
    ref: str = Field(default="", max_length=64)
    project_id: str | None = Field(default=None, max_length=64)
    brief: str = Field(default="", max_length=3000)  # 预算紧时用的短写法，由后端按整句整条挑好
    body: str = Field(default="", max_length=3000)  # 正文里有一部分另外按条交来时，这里是剩下的部分


class Said(BaseModel):
    """现场的一轮。text是原话，brief是一句大意。"""

    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=64)
    text: str = Field(max_length=1600)
    brief: str = Field(default="", max_length=400)
    keep: bool = False


class Row(BaseModel):
    """书架上的一条：往期的一答、一段代码、岗位说明的一句。后端只交状态和归属都没问题的。"""

    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=96)
    group: str = Field(min_length=1, max_length=64)  # 归在哪一段材料下面，引用时用那段的编号
    label: str = Field(default="", max_length=200)
    text: str = Field(min_length=1, max_length=3000)
    tip: str = Field(default="", max_length=200)  # 装不下时目录里怎么称呼它
    alias: str = Field(default="", max_length=4000)  # 别的说法，只用来排先后，不进提示词
    must: bool = False
    order: int | None = None  # 有先后顺序的按顺序列，没有的把最相关的放最后


class CaseFile(BaseModel):
    """后端随请求交来的案卷清单。"""

    model_config = ConfigDict(extra="forbid")
    budget: int = Field(default=4000, ge=200, le=12000)
    project_id: str | None = Field(default=None, max_length=64)
    marks: list[Mark] = Field(default_factory=list, max_length=8)
    turns: list[Said] = Field(default_factory=list, max_length=120)
    shelf: list[Row] = Field(default_factory=list, max_length=2000)
    blocked: list[str] = Field(default_factory=list, max_length=400)


_WIDE = re.compile(f"[{chr(0x3000)}-{chr(0x10FFFF)}]+")


def tokens(text: str) -> int:
    """按字数估算词元。中文约1.5个字一个词元，代码和英文约3.6个字符一个。"""
    wide = sum(map(len, _WIDE.findall(text)))
    return round(wide * 0.66 + (len(text) - wide) / 3.6)
