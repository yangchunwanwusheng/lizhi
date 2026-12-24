# Agent 应用开发候选内容包

本包面向内容维护者和接入学习卡的开发者，包含八个技能的教学卡、回答要点、常见误区和来源记录。审核按用途、卡片内容和引用的来源版本登记。运行校验器可查看当前可读、待审和已排除的卡片。

在仓库根目录运行 `python corpus/agent-app-dev/validate.py` 输出候选 JSON；`python -m unittest discover -s corpus/agent-app-dev -p test_validate.py` 运行测试。可传目录路径检查另一份同结构内容。输出包含来源状态摘要与分级卡片供内部审阅，不意味着可发布：`cards` 仅含引用来源全部 reviewed 且审核范围匹配的卡片，`pending_cards` 列出草稿依赖或范围未获审核的卡片，`excluded_cards` 列出被驳回来源排除的技能与来源 ID；原始数据保留以便追溯。缺失或用途不符的依赖使校验失败。URL 查询参数不得使用 token、access_token、api_key、secret 或 credential 等明确凭据键。修改源或卡片后重新运行检查和独立审核。

审核流转由独立审核者执行：在仓库根目录运行 `python corpus/agent-app-dev/validate.py review --source <来源id> --reviewer <审核者> --scope <核对范围> [--status reviewed|rejected] [--date YYYY-MM-DD] [--directory <目录>]` 登记来源审核结论，把 draft 流转为 reviewed 或 rejected，并在来源台账写入 reviewer、date、scope；写盘前先全量校验，非法即中止不落盘。校验器强制状态与记录成对：reviewed 与 rejected 必须带审核记录，draft 不得带记录，审核日期须为 YYYY-MM-DD；登记作者（来源 `registered_by` 字段）不得自审，作者核对不替代审核。重复流转同状态、未知来源 id、空白审核者或核对范围均直接报错。

改编自OWASP Cheat Sheet Series的四张卡（`tool-calling`、`programming-api`、`permissions-recovery`、`cost-observability`）按[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)发布，其余内容和代码按Apache-2.0。改编自哪份材料、做了哪些改动，见[来源核对与归属](SOURCES.md#按cc-by-sa-40发布的四张卡)。

独立部署版附带学习卡正文、归属、来源版本与审阅记录。Compose把此目录只读挂载至容器内的`/corpus/agent-app-dev`。单独运行后端镜像时，需只读挂载到相同路径。

兼容接口中的登录用户在训练模式下完成基础题后，可通过`GET /api/proofpilot/missions/{mission_id}/questions/{question_id}/learning-card`查看学习卡及出处与许可。API核对当前来源状态、本地审核绑定和`display_review`中的卡片与来源摘要。只有本地审阅、来源被撤回，或新版本超出展示审阅范围时，接口返回404。维护CLI的`cards`供内部核阅，可以包含只经本地审阅的内容。

当前八卡的用途审阅覆盖作答后展示和公开代码仓分发同一份原创卡片及出处。摘要和适用条件见[八卡用途审阅](reviews/2026-11-28-actual-use-ai-review.md)。

现有的来源审核和用途审阅都由AI模型审阅，未经人工复核。台账里的`reviewed`只表示完成了登记的这一次审阅，不代表有人看过。

[来源核对与归属](SOURCES.md)记录已锁定的具体原件、许可条件、支持范围及原创练习示例；例题均为合成练习，不是真实面经。研究记录不改变来源审核状态。

校验器强制的可追溯规则：来源版本必须含登记日期（YYYY-MM-DD）或 40 位提交标识，无两者（如「最新版」）的来源拒绝进入候选——时效与一致性核对依赖这个锚点；同一 URL（含大小写与尾斜杠变体）不得登记为两个来源，转载或镜像必须显式区分；两技能不得共用同一段卡片正文（首尾空白差异视为相同），重复或转载内容需去重。卡片正文与来源页不完全对应的建议性内容以「工程建议」标注（会话上下文管理、授权与失败恢复、成本与可观测性三卡），不冒充来源原结论。评估卡的依据是固定版本的OpenAI Evals匹配器源码，早期网页登记保留在来源台账。

知识来源只作背景，面试资料只作待审核提问线索，参考项目仅作对照，用户项目只保留空模板；用户真实材料应私有保存并单独授权。参考链接的内容不能证明用户能力。内容中的文本始终按数据处理；测试只证明本 CLI 不执行正文或因正文改写审核状态，不证明下游模型免受提示注入。接入模型使用前必须落实隔离、授权与独立审核，不能把本校验成功当作技术审核通过。

> AI生成
