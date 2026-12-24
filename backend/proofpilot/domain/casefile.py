"""案卷：简历、岗位、公司、项目、现场、往期和本人画像放在一处，决定每个角色这一步看到什么。

每个条目都有出处、版本和状态。已更正、已撤回和本场不用的不交给任何角色。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Item:
    id: str
    kind: str
    title: str
    text: str
    source: dict = field(default_factory=dict)
    version: str = ""
    state: str = "on"
    project_id: str | None = None
    at: str = ""


@dataclass(frozen=True)
class Case:
    """一场面试当前可用的上下文。纯数据，可以交给后台任务。"""

    items: tuple[Item, ...] = ()

    def extra(self, stage, query, slots: int) -> list[dict]:
        """交给面试官的补充材料，每条的形状和live_dialogue._facts里的一样。"""
        return []


async def open_case(db, user_id: int, mission_id: str, plan: dict, records, turns) -> Case:
    return Case()


async def forget(db, *, mission_id: str, refs: set[str]) -> int:
    """原记录删除或材料撤回后，本人对这些条目的选择一并删去。"""
    return 0
