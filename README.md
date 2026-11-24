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
# 1. 离线快速基准（CodeClaim-Bench + Judge-Oracle-Bench + BORA 3.0 200 人蒙特卡洛仿真）
uv --directory backend run python ../benchmarks/run_all_benchmarks.py

# 2. 真实外部开源仓库 + 真实大模型消融（click / humanize / tabulate / dateutil + Live LLM）
uv --directory backend run python ../benchmarks/run_real_world_eval.py
```

### 真实世界消融结果（模型：`Qwen/Qwen2.5-7B-Instruct`，完整原始记录见 `benchmarks/real_world_results.json`）

| 实验基准 | 基线 / 对照组 | ProofPilot 2.0 升级方案 | 核心提升 |
|---|---|---|---|
| **真实外部开源库纯中文检索**（`click` / `humanize` / `tabulate` / `dateutil` 共 12 条冻结题） | `v1 ASCII`：File Hit@3 **0/12 (0.0%)**；静态词典+AST：**9/12 (75.0%)** | **LLM 动态双语分解 + AST 滑窗图谱**：File Hit@3 **12/12 (100.0%)**，关键行相交 **8/12 (66.7%)** | File Hit@3 **+100.0%**（较静态词典 **+25.0%**） |
| **跨领域 2-Stage Critic-Verifier 判分消融**（10 题，含 PG / Redis Lua / HTTP 307 / asyncio 陷阱） | Stage-1 单模型初审：伪缺口率 **5/6 (83.3%)**，前提陷阱拦截 **0/4 (0.0%)** | **Stage-2 独立对抗 Critic + 确定性闭环**：伪缺口率 **0/6 (0.0%)**，前提陷阱拦截 **4/4 (100.0%)**，真缺口裁决召回 **4/4 (100.0%)** | 伪缺口率 **-83.3%**，真缺口零放水（延迟权衡：2.5s → 17.2s） |
| **BORA 3.0 抗污染主动认证仿真**（200 考生 × 4 技能，强提示污染压力） | 单轨朴素认证：误认证率 FCR **73.2%**；固定轮询：平均 **16.0 题** | **双轨分离 + 8 域 DAG-VoI + Wald SPRT**：FCR **0.0%**，认证准确率 **97.6%**，平均 **6.17 题** | 误认证率 **-73.2%**，预算节省 **61.4%**，死循环 **0** |

---

## 开源协议与第三方声明

本项目采用 **Apache License 2.0**（详见 [LICENSE](LICENSE) 与 [NOTICE](NOTICE)），完全满足 openJiuwen 智能体创新大赛开源规范，并规范保留历史原型参考（Yuxi, MIT）及 openJiuwen 社区组件版权声明。
