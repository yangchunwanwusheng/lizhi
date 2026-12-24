"""案卷清单的格式。不依赖框架，后端的契约测试也能直接读。"""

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


class Said(BaseModel):
    """现场的一轮。text是原话，brief是一句大意。"""

    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=64)
    text: str = Field(max_length=1600)
    brief: str = Field(default="", max_length=400)
    keep: bool = False


class CaseFile(BaseModel):
    """后端随请求交来的案卷清单。"""

    model_config = ConfigDict(extra="forbid")
    budget: int = Field(default=1500, ge=200, le=12000)
    project_id: str | None = Field(default=None, max_length=64)
    marks: list[Mark] = Field(default_factory=list, max_length=8)
    turns: list[Said] = Field(default_factory=list, max_length=120)
    blocked: list[str] = Field(default_factory=list, max_length=400)


def tokens(text: str) -> int:
    """按字数估算词元。中文约1.5个字一个词元，代码和英文约3.6个字符一个。"""
    wide = sum(ord(c) >= 0x3000 for c in text)
    return round(wide * 0.66 + (len(text) - wide) / 3.6)
