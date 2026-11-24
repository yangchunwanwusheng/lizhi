"""AST 驱动的反事实代码变异探针（Counterfactual Code Mutation Probing）。

核心学术与产品突破：
- 告别“讲讲你怎么做缓存/幂等”这类可背稿的泛问；
- 自动针对候选人真实项目源码中的关键语句构造最小语义故障 Diff（红绿对比视图）；
- 每个变异自带确定性因果锚点（Deterministic Fault Oracle），既防 Vibe Coding 蒙混，
  又为后续 Critic-Verifier 评判提供客观真值锚点，显著降低单模型误判率。
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from typing import Any


@dataclass
class CounterfactualProbe:
    """一条基于真实项目源码生成的反事实代码变异追问题。"""

    probe_id: str
    mutation_type: str  # "order_swap" | "guard_weaken" | "dedup_drop" | "resilience_drop" | "branch_invert"
    mutation_label: str
    path: str
    symbol: str
    line_start: int
    line_end: int
    before_code: str
    after_code: str
    unified_diff: str
    question: str
    deterministic_oracle: str
    expected_reasoning_points: list[str] = field(default_factory=list)
    skill_domain: str = "permissions-recovery"

    def to_dict(self) -> dict[str, Any]:
        return {
            "probe_id": self.probe_id,
            "mutation_type": self.mutation_type,
            "mutation_label": self.mutation_label,
            "path": self.path,
            "symbol": self.symbol,
            "line_start": self.line_start,
            "line_end": self.line_end,
            "before_code": self.before_code,
            "after_code": self.after_code,
            "unified_diff": self.unified_diff,
            "question": self.question,
            "deterministic_oracle": self.deterministic_oracle,
            "expected_reasoning_points": self.expected_reasoning_points,
            "skill_domain": self.skill_domain,
        }


def _make_diff(path: str, before: str, after: str) -> str:
    diff_lines = difflib.unified_diff(
        before.splitlines(),
        after.splitlines(),
        fromfile=f"a/{path}",
        tofile=f"b/{path} (counterfactual-mutation)",
        lineterm="",
        n=2,
    )
    return "\n".join(diff_lines)


def _try_order_swap(path: str, symbol: str, line_start: int, code: str) -> CounterfactualProbe | None:
    """变异 1：调换持久化提交（commit/flush/save）与外部投递（dispatch/enqueue/send）顺序。"""
    lines = code.splitlines()
    commit_idx = next((i for i, ln in enumerate(lines) if re.search(r"\.(?:commit|flush|save)\(", ln)), None)
    dispatch_idx = next(
        (i for i, ln in enumerate(lines) if re.search(r"(?:dispatch|enqueue|publish|send|post)\(", ln)),
        None,
    )
    if commit_idx is None or dispatch_idx is None or abs(commit_idx - dispatch_idx) > 6 or commit_idx == dispatch_idx:
        return None

    mutated = list(lines)
    mutated[commit_idx], mutated[dispatch_idx] = mutated[dispatch_idx], mutated[commit_idx]
    after = "\n".join(mutated)
    diff = _make_diff(path, code, after)
    return CounterfactualProbe(
        probe_id=f"cf-order-{symbol}-{line_start}",
        mutation_type="order_swap",
        mutation_label="事务与外部副作用时序反转",
        path=path,
        symbol=symbol,
        line_start=line_start,
        line_end=line_start + len(lines) - 1,
        before_code=code,
        after_code=after,
        unified_diff=diff,
        question=(
            f"在你的 `{path}`（`{symbol}`）中，如果像左侧 Diff 一样把持久化提交与外部投递的顺序互换：\n"
            "1）当数据库提交失败或回滚，但外部队列/请求已经发出时，系统会出现什么具体的不一致现象？\n"
            "2）你在生产环境如何通过日志、回执或补偿机制观测并兜底这类竞态？"
        ),
        deterministic_oracle=(
            "先投递外部副作用再提交数据库事务，会在数据库回滚/崩溃时产生无法撤回的幽灵作业（Ghost Job），"
            "或者导致下游 Worker 提前消费时查不到尚未提交的数据库行（Read Committed 下读到 0 行）。"
            "正确做法是先持久化事务提交，再异步投递，并配合后台 Pending 补偿扫描与幂等键去重。"
        ),
        expected_reasoning_points=[
            "指出数据库未提交前下游可能读不到记录或回滚后产生幽灵任务",
            "区分本地事务一致性与外部副作用的 at-least-once 语义",
            "说明如何通过幂等键、状态机或 pending 扫描补偿恢复",
        ],
        skill_domain="permissions-recovery",
    )


def _try_guard_weaken(path: str, symbol: str, line_start: int, code: str) -> CounterfactualProbe | None:
    """变异 2：弱化权限/状态白名单或关键边界比较符（== → !=，<= → <，删除 user_id 约束）。"""
    lines = code.splitlines()

    # 2a. 状态白名单松动：== "active" / == 'committed' → != 'revoked' / != 'failed'
    for idx, ln in enumerate(lines):
        m = re.search(r"(status\s*==\s*)(['\"])(active|committed|reviewed|approved)\2", ln)
        if m:
            mutated = list(lines)
            mutated[idx] = ln[: m.start()] + "status != 'revoked'" + ln[m.end() :]
            after = "\n".join(mutated)
            return CounterfactualProbe(
                probe_id=f"cf-guard-status-{symbol}-{line_start + idx}",
                mutation_type="guard_weaken",
                mutation_label="白名单状态守卫退化为黑名单",
                path=path,
                symbol=symbol,
                line_start=line_start,
                line_end=line_start + len(lines) - 1,
                before_code=code,
                after_code=after,
                unified_diff=_make_diff(path, code, after),
                question=(
                    f"观察 `{path}:{symbol}` 中的反事实 Diff：如果把白名单校验 `{m.group(0)}` 改成黑名单 `status != 'revoked'`，"
                    "当系统存在 `draft`、`deleted`、`cancelled` 或未来新增中间态数据时，会引发什么越界行为？"
                ),
                deterministic_oracle=(
                    "白名单（fail-closed）只放行明确合法的状态；退化为黑名单 `!= 'revoked'` 后，"
                    "所有未列举的状态（如 draft/deleted/pending/failed）都会错误穿透过滤条件，导致未审核或已删除数据泄漏。"
                ),
                expected_reasoning_points=[
                    "指出 fail-closed 白名单与黑名单排除的本质差异",
                    "举出至少一种会被错误放行的非法或中间状态（如 deleted/draft/failed）",
                    "说明该泄漏对下游 RAG 检索或业务决策的具体危害",
                ],
                skill_domain="rag",
            )

    # 2b. 归属/权限条件移除（如 user_id == ...）
    for idx, ln in enumerate(lines):
        m = re.search(r",\s*[A-Za-z_]*\.?user_id\s*==\s*[^,\)]+", ln)
        if m:
            mutated = list(lines)
            mutated[idx] = ln[: m.start()] + ln[m.end() :]
            after = "\n".join(mutated)
            return CounterfactualProbe(
                probe_id=f"cf-guard-auth-{symbol}-{line_start + idx}",
                mutation_type="guard_weaken",
                mutation_label="租户/对象归属校验缺失",
                path=path,
                symbol=symbol,
                line_start=line_start,
                line_end=line_start + len(lines) - 1,
                before_code=code,
                after_code=after,
                unified_diff=_make_diff(path, code, after),
                question=(
                    f"在 `{path}:{symbol}` 中，如果像 Diff 那样移除了查询条件里的 `user_id` 归属过滤（仅靠前端路由隐藏入口），"
                    "攻击者或经过 Prompt Injection 的 Agent 工具调用会造成什么具体风险？应该返回 403 还是 404，为什么？"
                ),
                deterministic_oracle=(
                    "移除服务端仓储层的 user_id 归属过滤会导致水平越权（IDOR），攻击者或被注入的 Tool Call 可直接读取/篡改他人任务数据；"
                    "在对象归属查询层统一返回 404 可避免暴露他人资源 ID 是否存在的侧信道。"
                ),
                expected_reasoning_points=[
                    "指出水平越权（IDOR）与前端隐藏非安全边界",
                    "说明 Prompt Injection 触发恶意工具参数时的危害",
                    "解释服务端仓储层 fail-closed 与统一 404 防探测原则",
                ],
                skill_domain="tools-mcp",
            )

    # 2c. 边界不等式松动（<= → < 或 >= → >）
    for idx, ln in enumerate(lines):
        if "if " in ln or "elif " in ln or "while " in ln:
            m = re.search(r"(<=|>=)", ln)
            if m:
                op = m.group(1)
                new_op = "<" if op == "<=" else ">"
                mutated = list(lines)
                mutated[idx] = ln[: m.start()] + new_op + ln[m.end() :]
                after = "\n".join(mutated)
                return CounterfactualProbe(
                    probe_id=f"cf-guard-bound-{symbol}-{line_start + idx}",
                    mutation_type="guard_weaken",
                    mutation_label="临界边界条件偏移（Off-by-One）",
                    path=path,
                    symbol=symbol,
                    line_start=line_start,
                    line_end=line_start + len(lines) - 1,
                    before_code=code,
                    after_code=after,
                    unified_diff=_make_diff(path, code, after),
                    question=(
                        f"如果将 `{path}:{symbol}` 第 {line_start + idx} 行的边界判断 `{op}` 改为 `{new_op}`，"
                        "请构造一个恰好触发行为分歧的临界输入，并说明这会对上游调用方或用户造成什么实际后果？"
                    ),
                    deterministic_oracle=(
                        f"当左右两侧值恰好相等时，原代码 `{op}` 成立而变异后 `{new_op}` 不成立，导致临界值落入错误分支（如超时未回收、预算恰好归零被误拒或越界写入）。"
                    ),
                    expected_reasoning_points=[
                        "准确给出两侧恰好相等时的临界输入样例",
                        "推导原代码与变异代码在该临界点上的执行路径差异",
                        "结合业务语境说明该 off-by-one 漏洞的可见影响",
                    ],
                    skill_domain="programming-api",
                )
    return None


def _try_dedup_drop(path: str, symbol: str, line_start: int, code: str) -> CounterfactualProbe | None:
    """变异 3：弱化幂等键/去重指纹校验（去掉 fingerprint 比对或 mission_id 隔离维度）。"""
    lines = code.splitlines()
    for idx, ln in enumerate(lines):
        if re.search(r"fingerprint\s*(!=|==)", ln):
            mutated = list(lines)
            mutated[idx] = re.sub(r"fingerprint\s*(!=|==)\s*\S+", "False  # 移除了载荷指纹一致性校验", ln)
            after = "\n".join(mutated)
            return CounterfactualProbe(
                probe_id=f"cf-dedup-fp-{symbol}-{line_start + idx}",
                mutation_type="dedup_drop",
                mutation_label="幂等载荷指纹校验缺失",
                path=path,
                symbol=symbol,
                line_start=line_start,
                line_end=line_start + len(lines) - 1,
                before_code=code,
                after_code=after,
                unified_diff=_make_diff(path, code, after),
                question=(
                    f"在 `{path}:{symbol}` 中，如果像 Diff 那样删去 `fingerprint` 指纹校验、仅凭 `request_id` 做幂等拦截，"
                    "当客户端因 Bug 复用同一个 `request_id` 但传入了完全不同的业务参数时，系统会发生什么静默错误？"
                ),
                deterministic_oracle=(
                    "缺少参数指纹校验时，相同 request_id 但不同 payload 的冲突请求会被误当作正常重放（replay）静默返回旧结果，"
                    "而不是抛出 409 Conflict，导致用户以为新参数已生效而产生严重的业务状态错乱。"
                ),
                expected_reasoning_points=[
                    "区分“同键同参（安全重放）”与“同键异参（必须拒绝冲突 409）”",
                    "指出静默返回旧结果给调用方带来的误导性后果",
                    "说明指纹哈希如何规范化序列化（如 sort_keys）防止误报冲突",
                ],
                skill_domain="permissions-recovery",
            )
    return None


def _try_resilience_drop(path: str, symbol: str, line_start: int, code: str) -> CounterfactualProbe | None:
    """变异 4：移除 timeout / 异常保护，检验故障隔离与降级设计。"""
    lines = code.splitlines()
    for idx, ln in enumerate(lines):
        m = re.search(r",?\s*timeout\s*=\s*[^,\)]+", ln)
        if m:
            mutated = list(lines)
            mutated[idx] = ln[: m.start()] + ln[m.end() :]
            after = "\n".join(mutated)
            return CounterfactualProbe(
                probe_id=f"cf-timeout-{symbol}-{line_start + idx}",
                mutation_type="resilience_drop",
                mutation_label="外部调用超时保护移除",
                path=path,
                symbol=symbol,
                line_start=line_start,
                line_end=line_start + len(lines) - 1,
                before_code=code,
                after_code=after,
                unified_diff=_make_diff(path, code, after),
                question=(
                    f"如果将 `{path}:{symbol}` 中的 `timeout` 参数移除（见左侧 Diff），"
                    "当上游模型网关或远端仓库发生 TCP 半开/慢响应时，你的 Worker 协程池与预算账本会出现什么连锁雪崩？"
                ),
                deterministic_oracle=(
                    "缺少显式 connect/read timeout 时，外部 I/O 可能无限期挂起，耗尽 Worker 并发槽位与数据库连接，导致整个任务队列假死；"
                    "同时预算预留（reserved）长期无法释放或结算，造成用户额度被锁死。"
                ),
                expected_reasoning_points=[
                    "指出连接/读取无限挂起导致 Worker 槽位或连接池耗尽（雪崩）",
                    "说明对任务租约/预算预留释放机制的影响",
                    "区分 connect timeout 与 read timeout 以及超时后的取消/重试策略",
                ],
                skill_domain="cost-observability",
            )
    return None


def _try_branch_invert(path: str, symbol: str, line_start: int, code: str) -> CounterfactualProbe | None:
    """变异 5（通用兜底）：反转首个核心控制流 `if` 条件，构造必有差异的反事实代码追问。"""
    lines = code.splitlines()
    for idx, ln in enumerate(lines):
        stripped = ln.lstrip()
        if stripped.startswith("if ") and stripped.endswith(":") and "__name__" not in stripped:
            indent = ln[: len(ln) - len(stripped)]
            cond = stripped[3:-1].strip()
            if cond.startswith("not "):
                inverted = cond[4:].strip()
            else:
                inverted = f"not ({cond})"
            mutated = list(lines)
            mutated[idx] = f"{indent}if {inverted}:"
            after = "\n".join(mutated)
            return CounterfactualProbe(
                probe_id=f"cf-branch-{symbol}-{line_start + idx}",
                mutation_type="branch_invert",
                mutation_label="核心控制流分支反转",
                path=path,
                symbol=symbol,
                line_start=line_start,
                line_end=line_start + len(lines) - 1,
                before_code=code,
                after_code=after,
                unified_diff=_make_diff(path, code, after),
                question=(
                    f"观察 `{path}:{symbol}` 第 {line_start + idx} 行的反事实 Diff（条件 `{cond}` 被反转为 `{inverted}`）：\n"
                    "1）请给出一个具体输入，追踪原实现与变异实现分别会返回什么结果或触发什么副作用？\n"
                    "2）为什么这里必须做这个前置判断，现有测试能否立刻捕获这次破坏？"
                ),
                deterministic_oracle=(
                    f"反转前置判断 `{cond}` 会导致合法输入走入异常/兜底分支，而原本应被拦截的边界输入穿透进入主执行路径，"
                    "说明该条件承担了核心状态守卫或分支路由职责；有效单元测试应包含覆盖该条件真/假两侧的成对断言。"
                ),
                expected_reasoning_points=[
                    "能针对该条件构造真/假两侧的具体输入样本",
                    "能准确描述变异后执行流与返回值的具体偏差",
                    "能说明如何用自动化测试断言锁定该分支契约",
                ],
                skill_domain="programming-api",
            )
    return None


def generate_counterfactual_probes(
    evidence_units: list[dict[str, Any]],
    *,
    max_probes: int = 3,
) -> list[CounterfactualProbe]:
    """从检索到的代码证据列表中，按工程含金量优先级生成反事实变异追问。"""
    strategies = (
        _try_order_swap,
        _try_dedup_drop,
        _try_guard_weaken,
        _try_resilience_drop,
        _try_branch_invert,
    )
    probes: list[CounterfactualProbe] = []
    seen_keys: set[tuple[str, str]] = set()

    for unit in evidence_units:
        path = str(unit.get("path", ""))
        symbol = str(unit.get("symbol", "module"))
        code = str(unit.get("excerpt") or unit.get("code") or "")
        line_start = int(unit.get("line_start") or 1)
        if not code.strip() or path.lower().endswith((".md", ".rst", ".txt")):
            continue

        for strategy in strategies:
            probe = strategy(path, symbol, line_start, code)
            if probe is None:
                continue
            key = (path, probe.mutation_type)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            probes.append(probe)
            break
        if len(probes) >= max_probes:
            break
    return probes
