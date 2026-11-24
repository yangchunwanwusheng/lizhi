# ProofPilot 砺知 2.0

**面向 AI 协同开发时代的「可执行证据驱动型」工程能力穿透与自适应认证智能体平台**  
Powered by **openJiuwen** · Licensed under **Apache License 2.0**

> **核心命题**：在 AI 编程工具普及的 Vibe Coding 时代，“简历写了”且“GitHub 代码真存在”已不再等于候选人真正掌握工程能力。ProofPilot 将简历主张、真实源码 AST、反事实故障 Diff 追问、抗污染贝叶斯认证（BORA 3.0）与隔离 Mini-Agent 故障沙盒贯通为单一可验证闭环。

---

## 三大前沿技术突破

1. **双语 AST 代码图谱检索 + 反事实代码变异追问（Counterfactual Code Probing）**
   - **全仓双语路由 + AST 完整符号切片**：打破路径字母截断与 18 行硬截断，纯中文行为描述精准命中实现与前置条件分支。
   - **三类高价值体检**：秒级识别 **Ghost Claim（幽灵主张）**、**Paper Armor（纸面防御）**、**Vibe-Coding Blindspot（AI 生成盲区）**。
   - **红绿 Diff 反事实追问 + Critic-Verifier 双审**：基于真实代码构造最小语义故障 Diff 与确定性因果锚点，结合原话引号对齐与题干前提合法性核查，根治单模型“把正确回答判漏”的历史顽疾。
2. **BORA 3.0 · 抗污染分层贝叶斯主动认证引擎（DAG-VoI + SPRT）**
   - **成长轨 vs 认证轨分离**：训练与提示辅助进入成长轨提供即时正反馈；仅零污染、跨题族、首次独立通过的工程实操进入认证似然。
   - **8 域先修 DAG + Wald SPRT 最优早停**：在严格控制误认证率（FCR ≤ 0.10）的同时，通过预期方差缩窄 / 多资源成本比（VoI / Cost）与防卡死退避动态决策，兼顾覆盖效率与学术严谨性。
3. **openJiuwen 全生态协同 + Mini-Agent 故障修复实验台**
   - 深度整合 `openJiuwen Agent Core`（确定性工作流与裁决）、`CodeSearch`（含团队向社区贡献的 `codesearch-opaque-ids.patch` 修复超过 $2^{53}$ 的大整数片段 ID 失真 Bug）、`Agent Memory`（任务内纠偏与一键遗忘治理）、以及 `JiuwenSwarm` 标杆架构双栏对照卡。
   - 内置 4 大 Python Mini-Agent 故障修复沙盒（Tool Router 提示注入拦截、RAG 撤销泄漏与引用闭合、Worker 幂等提交恢复、AI Eval 防污染分母审计）。

---

## 60 秒零 Docker 极速启动（普惠开源模式）

依赖：Python 3.11+ (`uv`)、Node.js 20+。无需安装 PostgreSQL、Redis 或 Milvus 即可体验完整闭环：

```powershell
# 1. 安装后端并跑通测试
uv --directory backend sync --extra dev
uv --directory backend run pytest -q

# 2. 安装前端
cd frontend && npm install && cd ..

# 3. 一键启动前后端（后端 8000 / 前端 5175）
.\scripts\dev.ps1
```

打开浏览器访问 **http://127.0.0.1:5175**，即可零登录体验「60 秒极速体检 → 反事实 Diff 面试 → 交互式证据图谱 → BORA 3.0 驾驶舱 → Mini-Agent 真沙盒 → JiuwenSwarm 标杆对照」！

如需生产级 PostgreSQL + 独立 openJiuwen 微服务部署，请执行 `docker compose up -d --build`。

---

## 一键复现论文与国赛评测基准

```bash
uv --directory backend run python ../benchmarks/run_all_benchmarks.py
```

输出三组量化对照结果至 `benchmarks/results_summary.json`（涵盖 `CodeClaim-Bench`、`Judge-Oracle-Bench` 与 `BORA-3.0-Eval` 200 人蒙特卡洛仿真）。

---

## 开源协议与第三方声明

本项目采用 **Apache License 2.0**（详见 [LICENSE](LICENSE) 与 [NOTICE](NOTICE)），完全满足 openJiuwen 智能体创新大赛开源规范，并规范保留历史原型参考（Yuxi, MIT）及 openJiuwen 社区组件版权声明。
