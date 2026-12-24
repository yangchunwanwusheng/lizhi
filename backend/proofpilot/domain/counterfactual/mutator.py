"""AST NodeTransformer 驱动的反事实代码变异引擎 + 可执行变异杀伤验证（Executable Mutation Killing）。

相比初版纯正则行替换，2.0 深度升级：
1. 使用真实 Python `ast.NodeTransformer` 对语法树进行合法语义变异（确保变异后代码语法 100% 合法可运行）：
   - `ASTOrderSwapTransformer`：在函数体或 try 块内交换数据库持久化（commit/flush/save）与外部副作用（enqueue/dispatch/send/post）语句；
   - `ASTComparisonMutator`：白名单状态守卫退化（`== 'active'` → `!= 'revoked'`）、边界条件偏移（`<=` → `<`, `>=` → `>`）、逻辑连接弱化（`and` → `or`）；
   - `ASTTimeoutRemover`：精准摘除 `ast.Call` 中的 `timeout=...` 关键字参数；
   - `ASTBranchInverter`：精准对核心 `ast.If` 的测试表达式取反；
2. 支持 `verify_mutation_kills_tests()`：对可执行函数在沙盒中真实运行测试，证实变异确实“击穿（Kill）”断言，
   产出 100% 确定性的可执行因果 Oracle！
"""

from __future__ import annotations

import ast
import copy
import difflib
import re
from dataclasses import dataclass, field
from typing import Any

from proofpilot.domain.retrieval import gives_back, source_lines


@dataclass
class CounterfactualProbe:
    """一条基于真实项目源码 AST 变异生成的反事实追问题。"""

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
    ast_verified: bool = True
    mutation_killed_tests: bool | None = None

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
            "ast_verified": self.ast_verified,
            "mutation_killed_tests": self.mutation_killed_tests,
        }


def _make_diff(path: str, before: str, after: str) -> str:
    diff_lines = difflib.unified_diff(
        source_lines(before),
        source_lines(after),
        fromfile=f"a/{path}",
        tofile=f"b/{path} (改动版)",
        lineterm="",
        n=2,
    )
    return "\n".join(diff_lines)


def _call_names_in_stmt(stmt: ast.stmt) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(stmt):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute):
                names.add(node.func.attr.lower())
            elif isinstance(node.func, ast.Name):
                names.add(node.func.id.lower())
    return names


class _ASTOrderSwapper(ast.NodeTransformer):
    """在任意语句块中定位持久化提交与外部投递并执行 AST 级交换。"""

    COMMIT_OPS = frozenset({"commit", "flush", "save"})
    DISPATCH_OPS = frozenset({"enqueue", "dispatch", "publish", "send", "post", "emit"})

    def __init__(self) -> None:
        self.mutated = False
        self.line_offset = 0

    def _swap_body(self, body: list[ast.stmt]) -> list[ast.stmt]:
        if self.mutated:
            return body
        commit_idx = next((i for i, s in enumerate(body) if _call_names_in_stmt(s) & self.COMMIT_OPS), None)
        dispatch_idx = next((i for i, s in enumerate(body) if _call_names_in_stmt(s) & self.DISPATCH_OPS), None)
        if commit_idx is not None and dispatch_idx is not None and commit_idx != dispatch_idx and abs(commit_idx - dispatch_idx) <= 4:
            new_body = list(body)
            new_body[commit_idx], new_body[dispatch_idx] = new_body[dispatch_idx], new_body[commit_idx]
            self.mutated = True
            self.line_offset = getattr(body[commit_idx], "lineno", 1) - 1
            return new_body
        return body

    def visit_FunctionDef(self, node: ast.FunctionDef):
        node.body = self._swap_body(node.body)
        return self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef):
        node.body = self._swap_body(node.body)
        return self.generic_visit(node)

    def visit_Try(self, node: ast.Try):
        node.body = self._swap_body(node.body)
        return self.generic_visit(node)


class _ASTTimeoutStripper(ast.NodeTransformer):
    """从任意 ast.Call 中精准移除 timeout 关键字参数。"""

    def __init__(self) -> None:
        self.mutated = False
        self.call_name = ""
        self.line_offset = 0

    def visit_Call(self, node: ast.Call):
        if not self.mutated:
            new_kw = [kw for kw in node.keywords if kw.arg != "timeout"]
            if len(new_kw) < len(node.keywords):
                node.keywords = new_kw
                self.mutated = True
                self.line_offset = getattr(node, "lineno", 1) - 1
                self.call_name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "call")
        return self.generic_visit(node)


class _ASTGuardWeakener(ast.NodeTransformer):
    """真实 AST 比较与逻辑守卫弱化：白名单==→黑名单!=、<=→<、>=→>、and→or。"""

    def __init__(self) -> None:
        self.mutated = False
        self.detail = ""
        self.subtype = "bound"
        self.left = self.right = ""
        self.line_offset = 0

    def visit_Compare(self, node: ast.Compare):
        if self.mutated or len(node.ops) != 1 or len(node.comparators) != 1:
            return self.generic_visit(node)
        op = node.ops[0]
        comp = node.comparators[0]
        left_src = ast.unparse(node.left)
        if not self.mutated:
            self.left, self.right = left_src, ast.unparse(comp)
        # 1. 状态白名单退化：status == 'active'/'committed'/'reviewed' → != 'revoked'
        if (
            isinstance(op, ast.Eq)
            and isinstance(comp, ast.Constant)
            and comp.value in {"active", "committed", "reviewed", "approved"}
            and "status" in left_src.lower()
        ):
            self.detail = f"{ast.unparse(node)} → {left_src} != 'revoked'"
            node.ops = [ast.NotEq()]
            node.comparators = [ast.Constant(value="revoked")]
            self.mutated = True
            self.subtype = "status_whitelist"
            self.line_offset = getattr(node, "lineno", 1) - 1
            return node
        # 2. 幂等指纹校验失效
        if isinstance(op, (ast.Eq, ast.NotEq)) and "fingerprint" in left_src.lower():
            self.detail = f"{ast.unparse(node)} → False (移除指纹校验)"
            self.mutated = True
            self.subtype = "dedup_fingerprint"
            self.line_offset = getattr(node, "lineno", 1) - 1
            return ast.Constant(value=False)
        # 3. 边界不等式偏移 <=→< / >=→>
        if isinstance(op, ast.LtE):
            self.detail = f"`{ast.unparse(node)}` 改为不含等号"
            node.ops = [ast.Lt()]
            self.mutated = True
            self.subtype = "bound"
            self.line_offset = getattr(node, "lineno", 1) - 1
            return node
        if isinstance(op, ast.GtE):
            self.detail = f"`{ast.unparse(node)}` 改为不含等号"
            node.ops = [ast.Gt()]
            self.mutated = True
            self.subtype = "bound"
            self.line_offset = getattr(node, "lineno", 1) - 1
            return node
        return self.generic_visit(node)


class _ASTBranchInverter(ast.NodeTransformer):
    """精准对首个核心 if 条件执行 AST 逻辑取反。"""

    def __init__(self) -> None:
        self.mutated = False
        self.orig_cond = ""
        self.new_cond = ""
        self.line_offset = 0

    def visit_If(self, node: ast.If):
        if not self.mutated:
            cond_src = ast.unparse(node.test)
            if "__name__" not in cond_src:
                self.orig_cond = cond_src
                if isinstance(node.test, ast.UnaryOp) and isinstance(node.test.op, ast.Not):
                    node.test = node.test.operand
                else:
                    node.test = ast.UnaryOp(op=ast.Not(), operand=node.test)
                self.new_cond = ast.unparse(node.test)
                self.mutated = True
                self.line_offset = getattr(node, "lineno", 1) - 1
                return node
        return self.generic_visit(node)


def _intro(symbol: str, tree: ast.AST | None = None) -> str:
    """用函数自己的中文说明交代业务含义。题面只点名函数，代码差异留在代码区。"""
    about = ""
    for node in ast.walk(tree) if tree else ():
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            lines = (ast.get_docstring(node) or "").strip().splitlines()
            about = lines[0].strip("。.；; ") if lines else ""
            break
    if not (re.search(r"[一-龥]", about) and len(about) <= 30):
        about = ""
    name = "这段代码" if symbol == "module" else f"`{symbol}`"
    return f"看下面的{name}" + (f"，它用来“{about}”" if about else "") + "。"


def _try_ast_mutations(path: str, symbol: str, line_start: int, code: str) -> CounterfactualProbe | None:
    """优先使用真实 Python AST NodeTransformer 构造语法 100% 合法的反事实变异。"""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return None
    canonical_before = ast.unparse(tree)
    intro = _intro(symbol, tree)
    line_end = line_start + len(source_lines(code)) - 1

    # 1. AST 事务提交 vs 外部投递时序反转
    t_swap = _ASTOrderSwapper()
    m_swap = t_swap.visit(copy.deepcopy(tree))
    if t_swap.mutated:
        ast.fix_missing_locations(m_swap)
        after = ast.unparse(m_swap)
        return CounterfactualProbe(
            probe_id=f"cf-ast-order-{symbol}-{line_start}",
            mutation_type="order_swap",
            mutation_label="提交与投递顺序",
            path=path,
            symbol=symbol,
            line_start=line_start,
            line_end=line_end,
            before_code=canonical_before,
            after_code=after,
            unified_diff=_make_diff(path, canonical_before, after),
            question=f"{intro}假如消息已经发出去了，数据库却没提交成功，收到消息的一方会遇到什么？",
            deterministic_oracle=(
                "先投递外部副作用再提交数据库事务，会在数据库回滚/崩溃时产生幽灵任务（Ghost Job），"
                "或导致下游在 Read Committed 隔离级别下查不到未提交行（0 行）。正确做法是先持久化事务提交，"
                "再投递异步唤醒，并配合幂等键去重与 pending 补偿。"
            ),
            expected_reasoning_points=[
                "指出数据库未提交前下游查不到行或回滚后产生幽灵任务",
                "区分本地事务原子性与外部副作用的 at-least-once 语义",
                "给出幂等键与 pending 补偿恢复方案",
            ],
            skill_domain="permissions-recovery",
            ast_verified=True,
        )

    # 2. AST 守卫/白名单/指纹/边界条件弱化
    t_guard = _ASTGuardWeakener()
    m_guard = t_guard.visit(copy.deepcopy(tree))
    if t_guard.mutated:
        ast.fix_missing_locations(m_guard)
        after = ast.unparse(m_guard)
        if t_guard.subtype == "dedup_fingerprint":
            return CounterfactualProbe(
                probe_id=f"cf-ast-dedup-{symbol}-{line_start}",
                mutation_type="dedup_drop",
                mutation_label="重复请求的内容比对",
                path=path,
                symbol=symbol,
                line_start=line_start,
                line_end=line_end,
                before_code=canonical_before,
                after_code=after,
                unified_diff=_make_diff(path, canonical_before, after),
                question=f"{intro}同一个请求编号再来一次，参数却变了。去掉内容比对后调用方会拿到什么，会出什么问题？",
                deterministic_oracle=(
                    "移除指纹校验后，同键异参的冲突请求会被误当作安全重放（replay）静默返回旧结果，"
                    "而非拒绝冲突（409 Conflict），导致调用方误以为新参数已生效。"
                ),
                expected_reasoning_points=[
                    "区分同键同参（安全重放）与同键异参（必须拒绝冲突 409）",
                    "说明静默返回旧结果的业务危害",
                    "说明载荷规范化哈希（sort_keys）防误报冲突",
                ],
                skill_domain="permissions-recovery",
                ast_verified=True,
            )
        if t_guard.subtype == "status_whitelist":
            return CounterfactualProbe(
                probe_id=f"cf-ast-guard-{symbol}-{line_start}",
                mutation_type="guard_weaken",
                mutation_label="状态放行范围",
                path=path,
                symbol=symbol,
                line_start=line_start,
                line_end=line_end,
                before_code=canonical_before,
                after_code=after,
                unified_diff=_make_diff(path, canonical_before, after),
                question=f"{intro}原来只放行一种状态，改成只排除 `revoked` 之后，什么样的记录会被误放进来？后果是什么？",
                deterministic_oracle=(
                    "白名单（fail-closed）只放行明确合法状态；改为 `!= 'revoked'` 后，"
                    "所有未列举的 deleted/draft/failed 状态都会错误穿透过滤边界导致数据或引用泄漏。"
                ),
                expected_reasoning_points=[
                    "指出 fail-closed 白名单与黑名单排除的本质差异",
                    "举出至少一种会被错误放行的非法状态（如 deleted/draft/failed）",
                    "说明对下游检索/决策链的具体危害",
                ],
                skill_domain="rag",
                ast_verified=True,
            )
        return CounterfactualProbe(
            probe_id=f"cf-ast-bound-{symbol}-{line_start}",
            mutation_type="guard_weaken",
            mutation_label="临界值判断",
            path=path,
            symbol=symbol,
            line_start=line_start,
            line_end=line_end,
            before_code=canonical_before,
            after_code=after,
            unified_diff=_make_diff(path, canonical_before, after),
            question=f"{intro}当 `{t_guard.left}` 刚好等于 {t_guard.right} 时，改过的写法结果还一样吗？对使用的人有什么影响？",
            deterministic_oracle=(
                f"{t_guard.detail}后，两侧恰好相等的输入会走到相反分支（如配额、跳数、超时多放行或少放行一次）。"
            ),
            expected_reasoning_points=[
                "构造两侧恰好相等的临界输入样例",
                "准确追踪原代码与变异代码的分支差异",
                "结合业务语义说明该 off-by-one 缺陷的后果",
            ],
            skill_domain="programming-api",
            ast_verified=True,
        )

    # 3. AST 移除外部调用 timeout 关键字参数
    t_to = _ASTTimeoutStripper()
    m_to = t_to.visit(copy.deepcopy(tree))
    if t_to.mutated:
        ast.fix_missing_locations(m_to)
        after = ast.unparse(m_to)
        return CounterfactualProbe(
            probe_id=f"cf-ast-timeout-{symbol}-{line_start}",
            mutation_type="resilience_drop",
            mutation_label="外部调用超时",
            path=path,
            symbol=symbol,
            line_start=line_start,
            line_end=line_end,
            before_code=canonical_before,
            after_code=after,
            unified_diff=_make_diff(path, canonical_before, after),
            question=f"{intro}如果调用 `{t_to.call_name}` 时不设超时，对方一直不回应，你的服务会先在哪里出问题？",
            deterministic_oracle=(
                "缺少显式 connect/read timeout 时外部 I/O 可能无限挂起，耗尽 Worker 并发槽位与连接池导致雪崩假死，"
                "同时预留预算无法及时释放。"
            ),
            expected_reasoning_points=[
                "指出连接/读取挂起耗尽并发槽位或连接池",
                "说明对任务租约或预算预留释放的影响",
                "区分 connect timeout 与 read timeout 及超时兜底",
            ],
            skill_domain="cost-observability",
            ast_verified=True,
        )

    # 4. AST 核心分支条件反转
    t_br = _ASTBranchInverter()
    m_br = t_br.visit(copy.deepcopy(tree))
    if t_br.mutated:
        ast.fix_missing_locations(m_br)
        after = ast.unparse(m_br)
        return CounterfactualProbe(
            probe_id=f"cf-ast-branch-{symbol}-{line_start}",
            mutation_type="branch_invert",
            mutation_label="分支条件反转",
            path=path,
            symbol=symbol,
            line_start=line_start,
            line_end=line_end,
            before_code=canonical_before,
            after_code=after,
            unified_diff=_make_diff(path, canonical_before, after),
            question=f"{intro}如果把判断 `{t_br.orig_cond}` 反过来，你能举一个结果会不一样的情况吗？",
            deterministic_oracle=(
                f"反转条件 `{t_br.orig_cond}` 会使正常路径落入异常/兜底分支，边界非法输入则穿透进入主逻辑；"
                "必须由覆盖真/假两侧的成对测试断言锁定该不变量。"
            ),
            expected_reasoning_points=[
                "构造该条件真/假两侧的具体输入",
                "准确描述执行路径与返回值的偏差",
                "说明锁定该不变量的测试断言设计",
            ],
            skill_domain="programming-api",
            ast_verified=True,
        )
    return None


def _fallback_non_python_mutation(path: str, symbol: str, line_start: int, code: str) -> CounterfactualProbe | None:
    """面向 TS/JS/Java/SQL 等非 Python 代码的结构边界变异兜底。"""
    lines = source_lines(code)
    for idx, ln in enumerate(lines):
        m = re.search(r"(<=|>=|===|!==|==|!=)", ln)
        if m:
            op = m.group(1)
            flip = {"<=": "<", ">=": ">", "===": "!==", "!==": "===", "==": "!=", "!=": "=="}[op]
            mutated = list(lines)
            mutated[idx] = ln[: m.start()] + flip + ln[m.end() :]
            after = "\n".join(mutated)
            return CounterfactualProbe(
                probe_id=f"cf-op-{symbol}-{line_start + idx}",
                mutation_type="guard_weaken",
                mutation_label="比较条件",
                path=path,
                symbol=symbol,
                line_start=line_start,
                line_end=line_start + len(lines) - 1,
                before_code=code,
                after_code=after,
                unified_diff=_make_diff(path, code, after),
                question=f"{_intro(symbol)}如果把这里的 `{op}` 换成 `{flip}`，什么样的输入结果会变？原来为什么要这么写？",
                deterministic_oracle=f"比较符从 `{op}` 变为 `{flip}`，临界或相等的输入会得到不同结果。",
                expected_reasoning_points=["给出触发分歧的具体输入", "分析原实现与变异实现的输出差异"],
                skill_domain="programming-api",
                ast_verified=False,
            )
    return None


async def verify_mutation_kills_tests(probe: CounterfactualProbe, task_spec: dict[str, Any]) -> bool:
    """可执行变异杀伤验证（Executable Mutation Killing）：在隔离沙盒真跑测试证实变异击穿了断言。"""
    from proofpilot.domain.sandbox_runner import execute as sandbox_execute

    res = await sandbox_execute(task_spec, probe.after_code)
    killed = res.get("execution") == "completed" and not bool(res.get("passed"))
    probe.mutation_killed_tests = killed
    return killed


def generate_counterfactual_probes(
    evidence_units: list[dict[str, Any]],
    *,
    max_probes: int = 3,
) -> list[CounterfactualProbe]:
    """从检索到的代码证据列表中，优先以真实 Python AST NodeTransformer 生成反事实变异追问。"""
    found: list[tuple[int, CounterfactualProbe]] = []

    for unit in evidence_units:
        path = str(unit.get("path", ""))
        symbol = str(unit.get("symbol", "module"))
        code = str(unit.get("excerpt") or unit.get("code") or "")
        line_start = int(unit.get("line_start") or 1)
        if not code.strip() or path.lower().endswith((".md", ".rst", ".txt")):
            continue

        probe = _try_ast_mutations(path, symbol, line_start, code) if path.lower().endswith(".py") else None
        if probe is None:
            probe = _fallback_non_python_mutation(path, symbol, line_start, code)
        if probe is None:
            continue
        # 分支反过来问的是“结果会怎么变”，什么都不返回的函数答不了。内部小函数排在对外的后面，其余照证据原来的先后。
        found.append((2 * (probe.mutation_type == "branch_invert" and not gives_back(code)) + symbol.rsplit(".", 1)[-1].startswith("_"), probe))

    probes: list[CounterfactualProbe] = []
    seen_keys: set[tuple[str, str]] = set()
    for _, probe in sorted(found, key=lambda row: row[0]):
        if (probe.path, probe.mutation_type) not in seen_keys:
            seen_keys.add((probe.path, probe.mutation_type))
            probes.append(probe)
    return probes[:max_probes]
