"""只读匿名汇总；缺失和重复不得当成独立成功。"""
import argparse
import csv
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from itertools import pairwise

PARTICIPANTS = ("participant_id", "consent", "selected", "gap_created")
EVENTS = ("participant_id", "seq", "at", "phase", "stage", "hint", "exposed_item", "result")
BOOL = {"yes", "no", "unknown"}


def read(path, columns):
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if tuple(reader.fieldnames or ()) != columns:
            raise ValueError(f"{path}: 表头不匹配")
        rows = list(reader)
    for row in rows:
        if None in row or any(v is None for v in row.values()):
            raise ValueError(f"{path}: 列数不匹配")
        if any(v != v.strip() for v in row.values()):
            raise ValueError(f"{path}: 字段首尾不能有空格")
    return rows


def timestamp(value):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", value):
        raise ValueError("时间须为YYYY-MM-DD HH:MM")
    return datetime.strptime(value, "%Y-%m-%d %H:%M")


def analyze(people, events):
    participants = {}
    for p in people:
        pid = p["participant_id"]
        if not re.fullmatch(r"P[0-9]{3,8}", pid) or pid in participants:
            raise ValueError("参与者编号须为唯一的P加3至8位数字")
        if p["consent"] not in {"yes", "no"} or p["selected"] not in {"yes", "no"}:
            raise ValueError(f"{pid}: consent和selected须为yes/no")
        if p["selected"] == "yes":
            if p["consent"] != "yes":
                raise ValueError(f"{pid}: 未同意不能选择错位")
            timestamp(p["gap_created"])
        elif p["gap_created"]:
            raise ValueError(f"{pid}: 未选择错位不能有发现时间")
        participants[pid] = p

    by_person = defaultdict(list)
    for e in events:
        pid = e["participant_id"]
        if pid not in participants or participants[pid]["selected"] != "yes":
            raise ValueError(f"{pid}: 事件无已同意且已选择错位的参与者")
        if not re.fullmatch(r"[1-9][0-9]*", e["seq"]):
            raise ValueError(f"{pid}: seq须为正整数")
        if e["phase"] not in {"practice", "transfer"} or e["stage"] not in {"1", "2", "3"}:
            raise ValueError(f"{pid}: phase或stage无效")
        if e["hint"] not in BOOL or e["exposed_item"] not in BOOL:
            raise ValueError(f"{pid}: hint或exposed_item无效")
        if e["result"] not in {"correct", "incorrect", "incomplete", "unknown"}:
            raise ValueError(f"{pid}: result无效")
        when = timestamp(e["at"])
        if when < timestamp(participants[pid]["gap_created"]):
            raise ValueError(f"{pid}: 事件早于错位发现")
        by_person[pid].append((int(e["seq"]), when, e))

    for pid, rows in by_person.items():
        rows.sort(key=lambda item: item[0])
        if [r[0] for r in rows] != list(range(1, len(rows) + 1)):
            raise ValueError(f"{pid}: seq须从1连续编号")
        if any(a[1] > b[1] for a, b in pairwise(rows)):
            raise ValueError(f"{pid}: seq与时间顺序不一致")

    counts = Counter()
    counts["招募记录"] = len(participants)
    counts["同意且选定错位"] = sum(p["selected"] == "yes" for p in participants.values())
    for pid, p in participants.items():
        if p["selected"] != "yes":
            continue
        rows = by_person[pid]
        counts["练习事件"] += sum(e["phase"] == "practice" for _, _, e in rows)
        counts["后续阶段事件"] += sum(e["stage"] != "1" for _, _, e in rows)
        first = [(seq, when, e) for seq, when, e in rows if e["phase"] == "transfer" and e["stage"] == "1"]
        counts["首次阶段重复正式事件"] += max(0, len(first) - 1)
        if not first:
            counts["未开始首次正式迁移"] += 1
            continue
        seq, when, e = first[0]
        counts["首次正式迁移事件"] += 1
        due = timestamp(p["gap_created"]).date() + timedelta(days=1)
        # 排除原因可重叠，显式输出各项，不相加为人数。
        flags = {"提前正式尝试": when.date() < due,
                 "使用或不确定提示": e["hint"] != "no",
                 "题目已暴露或不确定": any(previous["exposed_item"] != "no" for n, _, previous in rows if n <= seq),
                 "未完成或结果未知": e["result"] in {"incomplete", "unknown"}}
        for label, flagged in flags.items():
            counts[label] += flagged
        if not any(flags.values()):
            counts["独立且可判定"] += 1
            counts["独立正确"] += e["result"] == "correct"
            counts["独立错误"] += e["result"] == "incorrect"
    return counts


def main():
    parser = argparse.ArgumentParser(description="匿名首次迁移离线校验与描述统计")
    parser.add_argument("--participants", required=True)
    parser.add_argument("--events", required=True)
    args = parser.parse_args()
    try:
        c = analyze(read(args.participants, PARTICIPANTS), read(args.events, EVENTS))
    except (ValueError, OSError, csv.Error) as exc:
        print(f"校验失败：{exc}", file=sys.stderr)
        return 2
    labels = ("招募记录", "同意且选定错位", "未开始首次正式迁移", "首次正式迁移事件", "提前正式尝试",
              "使用或不确定提示", "题目已暴露或不确定", "未完成或结果未知", "独立且可判定", "独立正确", "独立错误",
              "首次阶段重复正式事件", "练习事件", "后续阶段事件")
    for label in labels:
        print(f"{label}: {c[label]}")
    print("排除原因可重叠；重复、练习和后续阶段按事件数统计。")
    print(f"独立正确率: {c['独立正确']}/{c['独立且可判定']}" if c["独立且可判定"] else "独立正确率: 无可判定数据")
    return 0


if __name__ == "__main__":
    sys.exit(main())
