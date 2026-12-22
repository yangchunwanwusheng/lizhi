"""今日训练推荐可用量。作答历史继续跨日参与技能判定。"""

from datetime import date

from proofpilot.core.datetime import SHANGHAI_TZ, UTC


def reported_tokens(usage: dict) -> int | None:
    if usage.get("mode") in {"offline_deterministic", "code_prediction", "llm_cached"}:
        return 0
    counts = [usage.get("prompt_tokens"), usage.get("completion_tokens")]
    if usage.get("usage_complete") is True and all(type(n) is int and n >= 0 for n in counts):
        return sum(counts)
    return None


def sum_tokens(counts: list[int | None]) -> int | None:
    return sum(counts) if None not in counts else None


def remaining_for_studio(ledger: dict, records: list) -> dict[str, int | None]:
    """账本已覆盖命令和后台作业。Studio直接提交另有持久记录，按计入日追加一次。"""
    accounts = ledger["accounts"]
    remaining_minutes = accounts["minutes"]["remaining"]
    remaining_runs = accounts["executions"]["remaining"]
    token_counts = []
    counted_workbench_challenges: set[str] = set()
    day = date.fromisoformat(ledger["day"])
    for record in records:
        saved = record.created_at
        # SQLite读取DateTime会丢掉时区；Record.created_at写入的是UTC。
        if saved.tzinfo is None:
            saved = saved.replace(tzinfo=UTC)
        if saved.astimezone(SHANGHAI_TZ).date() != day:
            continue
        data = record.data
        if record.kind == "attempt" and "hinted" in data and "mode" not in data:
            challenge_id = data.get("challenge_id") if data.get("source_channel") == "workbench" else None
            if challenge_id:
                if challenge_id not in counted_workbench_challenges:
                    remaining_minutes -= data["minutes"]
                    counted_workbench_challenges.add(challenge_id)
            else:
                remaining_minutes -= data["minutes"]
            remaining_runs -= int(data.get("execution") != "invalid_source")
        elif record.kind == "challenge_trial":
            remaining_runs -= int(data.get("execution") != "invalid_source")
        elif record.kind in {"reference_eval", "counterfactual_turn"}:
            remaining_minutes -= data.get("minutes", 0)
            token_counts.append(reported_tokens(data.get("usage") or {}))
        elif record.kind == "studio_scan" and data.get("evidence_origin") not in {"file", "none"}:
            # 旧版仓库或样例扫描未保存逐次用量，无法认定其为零。
            token_counts.append(data.get("query_tokens"))
    spent_tokens = sum_tokens(token_counts)
    tokens = accounts["tokens"]
    return {
        "minutes": max(0, remaining_minutes),
        "executions": max(0, remaining_runs),
        "tokens": max(0, tokens["remaining"] - spent_tokens)
        if tokens["measurement_complete"] and spent_tokens is not None else None,
    }
