# 来源核对与归属

本表列出八张背景教学卡使用的原件、版本、许可和技术依据。来源的审核记录保存在`manifest.json`，审查所覆盖的卡片与来源版本保存在`review-bindings.json`。现有的审核都由AI模型审阅，未经人工复核。随包分发的是中文教学说明和出处链接。

| 来源与归属 | 固定原件及SHA-256 | 公开许可及范围 | 卡片支持范围 |
| --- | --- | --- | --- |
| Sebastián Ramírez及FastAPI贡献者，FastAPI nested models | [原件](https://github.com/fastapi/fastapi/blob/05e6df7e906c3decba377c37548019973f40bf15/docs/en/docs/tutorial/body-nested-models.md)，`76c0b2e28c6dd92556ee8331fc438eee442dd6df8a1d71f655491276af038455` | [该版本MIT许可](https://github.com/fastapi/fastapi/blob/05e6df7e906c3decba377c37548019973f40bf15/LICENSE)，覆盖软件及相关文档；复制或实质部分须保留版权及许可声明 | `programming-api`的嵌套请求体、字段类型与验证；授权另引OWASP |
| OWASP Cheat Sheet Series贡献者，Authorization Cheat Sheet | [官方网页](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html)；[固定工作源](https://github.com/OWASP/CheatSheetSeries/blob/5254440ecf1a22dba9ddfab1608e4a70cdeb3964/cheatsheets/Authorization_Cheat_Sheet.md)，`fb8b6e5c60ed783025beeFB5049142FD9DA02D01F5C95DE18A19D26479737975` | [该版本CC BY-SA 4.0](https://github.com/OWASP/CheatSheetSeries/blob/5254440ecf1a22dba9ddfab1608e4a70cdeb3964/LICENSE.md)；共享时归属、链接许可、标示修改；改编材料适用同方式共享 | `tool-calling`副作用权限、`programming-api`资源权限及`permissions-recovery`每次请求授权；恢复幂等是另行标明的工程建议 |
| OWASP Cheat Sheet Series贡献者，Logging Cheat Sheet | [官方网页](https://cheatsheetseries.owasp.org/cheatsheets/Logging_Cheat_Sheet.html)；[固定工作源](https://github.com/OWASP/CheatSheetSeries/blob/5254440ecf1a22dba9ddfab1608e4a70cdeb3964/cheatsheets/Logging_Cheat_Sheet.md)，`55ed0b4e9b2a68dba0f5a26c817a20760632d91b315aa42bb33ecfe36cc7195d` | 同上CC BY-SA 4.0；适用范围和分享条件同上 | `cost-observability`不记录访问令牌等敏感数据；费用计算是工程建议 |
| OpenTelemetry文档贡献者，Signals | [固定原件](https://github.com/open-telemetry/opentelemetry.io/blob/1a3ae97ad83440227909abf93513259ad8896030/content/en/docs/concepts/signals/_index.md)，`bbe4edb682c77384331c7753c1e10d79f63a5c9aaE9FA1C23C59A267ED2C2C3A` | [该版本许可说明](https://github.com/open-telemetry/opentelemetry.io/blob/1a3ae97ad83440227909abf93513259ad8896030/README.md)：文档CC BY 4.0，代码Apache-2.0；共享文档或改编时归属、链接许可、标示修改 | `cost-observability`列举trace、metrics和logs并说明跨组件追踪；各信号的定义见下方三个固定子页，估算费用另需用量和单价 |

OWASP项目要求外部引用使用官方网页；固定工作源仅用于版本核验。以上不复制第三方正文。

## 按CC BY-SA 4.0发布的四张卡

`cards.json`里的下面四张卡改编自OWASP Cheat Sheet Series，连同本文“原创练习示例”里的三道题，按[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)发布，不适用仓库的Apache-2.0。转载或改编时要署名、给出许可链接、注明改动，并沿用同一许可。原作者是OWASP Cheat Sheet Series贡献者，改编由本项目完成，不代表原作者认可。内容按原样提供，不作担保。

| 卡片 | 改编自 | 做了哪些改动 |
| --- | --- | --- |
| `tool-calling` | Authorization Cheat Sheet | 把“每次请求都校验权限”和“检查要放在正确的位置”归纳成半句中文，用到工具调用的执行边界上；回答要点和常见误区为本项目所写 |
| `programming-api` | Authorization Cheat Sheet | 把“每次请求都校验权限”和“检查要放在服务端”归纳成一句中文，用来说明字段校验管不了业务权限；回答要点和常见误区为本项目所写 |
| `permissions-recovery` | Authorization Cheat Sheet | 把“每次请求都校验权限”“默认拒绝”“检查失败时安全退出”归纳成一句中文；常见误区由“不能依赖客户端检查”和“对象编号可能被猜到或篡改”两节归纳；恢复后重新授权和幂等恢复是本项目加的工程建议 |
| `cost-observability` | Logging Cheat Sheet | 把“访问令牌等通常不应直接写进日志”归纳成半句中文；追踪、指标和日志的说明来自OpenTelemetry文档；排查和估算费用的建议、回答要点和常见误区为本项目所写 |

另外四张卡和仓库里的代码按Apache-2.0发布。上游材料仍按各自的许可。

早期登记的五份OpenAI网页留作历史线索。当前工具、检索、评估、上下文和结构化输出五卡的技术依据见下方固定源码。`interview-candidate`仍缺可验证的面试原件和授权。`agent-core-reference`仅供参考项目对照，用户私有项目须由用户单独授权。

## 原创练习示例

下列均为合成练习，不是面经，也不暗示候选人有实际项目经历。

1. **输入模型与授权**：某接口接收包含多个条目的嵌套请求体。请求格式正确但资源属于另一账号时如何处理？可观察要点：说明模型负责结构和类型检查；服务端单独按当前调用者与资源检查授权，拒绝未授权操作。依据：`fastapi-models`、`authorization`。
2. **恢复与权限**：一个有副作用的任务恢复后，原调用者已失去资源权限，应在哪里检查？可观察要点：执行操作前再次检查当前权限；重复执行和幂等设计是工程建议，需按系统副作用验证。依据：`authorization`。
3. **可观测性**：一次请求跨过API和后台作业，如何定位延迟，并避免在日志泄露令牌？可观察要点：描述trace关联、metrics和logs的不同作用，日志排除访问令牌；计费另需用量和价格。依据：`signals`、`otel-traces`、`otel-metrics`、`otel-logs`、`logging`。

## 可观测性补充原件与逐句依据

OpenTelemetry文档贡献者，同一提交`1a3ae97ad83440227909abf93513259ad8896030`：

- [Traces](https://github.com/open-telemetry/opentelemetry.io/blob/1a3ae97ad83440227909abf93513259ad8896030/content/en/docs/concepts/signals/traces.md)，SHA-256 `e114163e1eecc33e146a502784c484ca482648a1f278c24ab4809262d2cc0061`，第86–89、153–160、343–381行支持父子span、上下文传播和跨进程/队列关联。
- [Metrics](https://github.com/open-telemetry/opentelemetry.io/blob/1a3ae97ad83440227909abf93513259ad8896030/content/en/docs/concepts/signals/metrics.md)，SHA-256 `891112f4c81851850b2d732f68c3ba58adf7d5e0017df5233408324307e18951`，第7–14、75–78行支持运行时测量和请求延迟直方图。
- [Logs](https://github.com/open-telemetry/opentelemetry.io/blob/1a3ae97ad83440227909abf93513259ad8896030/content/en/docs/concepts/signals/logs.md)，SHA-256 `20950feea860a7ce64b1d51b7e96e95f1bafb354f6a8e35021eb0ca058c2427d`，第8–9、23–24、46–48行支持带时间的日志和与其他信号关联；自动关联依赖文中所述条件，不能视作任意部署的保证。

OpenTelemetry文档采用CC BY 4.0。出处、许可和修改说明随卡片提供。OWASP Logging支持避免直接记录访问令牌。联合使用三种信号排查延迟和失败，以及根据用量和价格估算费用，均是本卡的工程建议。[文档许可](https://creativecommons.org/licenses/by/4.0/)

## 逐卡边界

工具调用卡依据SDK的工具定义和运行循环讨论调用与执行，执行处的授权依据另列OWASP。检索卡的事实核验、评估卡的回归样例设计、上下文卡的截断策略和结构化输出卡的业务语义检查均为工程建议。每张卡的审核范围以实际登记的正文和来源为准。

## 五张卡的固定代码依据

- `sdk-tool`：[src/agents/tool.py](https://github.com/openai/openai-agents-python/blob/36fa8f3e6324df11280f7156b1d105a25dfc718a/src/agents/tool.py)，commit `36fa8f3e6324df11280f7156b1d105a25dfc718a`，SHA-256 `a683c0eb0bc732971b0d6e55c1709b54b0c3cf9fbaf9ce5a843c5bf315ccca77`；OpenAI及贡献者，MIT，许可见对应仓库固定LICENSE。对应具体实现，卡片提供中文说明、回答要点和常见误区。
- `sdk-run`：[src/agents/_run_impl.py](https://github.com/openai/openai-agents-python/blob/36fa8f3e6324df11280f7156b1d105a25dfc718a/src/agents/_run_impl.py)，commit `36fa8f3e6324df11280f7156b1d105a25dfc718a`，SHA-256 `6dddf358580d94ec9ef7649048dac1d4e642be03a469b9eea7b48462e6b28a31`；OpenAI及贡献者，MIT，许可见对应仓库固定LICENSE。对应具体实现，卡片提供中文说明、回答要点和常见误区。
- `sdk-session`：[src/agents/memory/session.py](https://github.com/openai/openai-agents-python/blob/36fa8f3e6324df11280f7156b1d105a25dfc718a/src/agents/memory/session.py)，commit `36fa8f3e6324df11280f7156b1d105a25dfc718a`，SHA-256 `f5143523ba8687ff43cecc9477db2b48faf1441970ee392cfbaecdc58a8abefb`；OpenAI及贡献者，MIT，许可见对应仓库固定LICENSE。对应具体实现，卡片提供中文说明、回答要点和常见误区。
- `sdk-history`：[src/agents/run.py](https://github.com/openai/openai-agents-python/blob/36fa8f3e6324df11280f7156b1d105a25dfc718a/src/agents/run.py)，commit `36fa8f3e6324df11280f7156b1d105a25dfc718a`，SHA-256 `43c9eef74e88c2680852931bc425e700661e1436f0d4ab294a1f5aef83c91867`；OpenAI及贡献者，MIT，许可见对应仓库固定LICENSE。对应具体实现，卡片提供中文说明、回答要点和常见误区。
- `sdk-output`：[src/agents/agent_output.py](https://github.com/openai/openai-agents-python/blob/36fa8f3e6324df11280f7156b1d105a25dfc718a/src/agents/agent_output.py)，commit `36fa8f3e6324df11280f7156b1d105a25dfc718a`，SHA-256 `b5e4c52bcba750dddeb178661013b46d0198426d40c5de6b625783b7d4c50e0c`；OpenAI及贡献者，MIT，许可见对应仓库固定LICENSE。对应具体实现，卡片提供中文说明、回答要点和常见误区。
- `eval-match`：[evals/elsuite/basic/match.py](https://github.com/openai/evals/blob/8eac7a7de5215c907fbddc30efdaf316913eccdd/evals/elsuite/basic/match.py)，commit `8eac7a7de5215c907fbddc30efdaf316913eccdd`，SHA-256 `2a7da703e541faeddfe5365a39273ffbc4c6299b11c52efe67ec236e9c46dd46`；OpenAI及贡献者，MIT，许可见对应仓库固定LICENSE。对应具体实现，卡片提供中文说明、回答要点和常见误区。

OpenAI Agents SDK和OpenAI Evals的源码许可分别见所列固定版本。评估卡仅使用匹配器实现的证据，未使用其评测数据集。课程包中的三道完整示例列于“原创练习示例”。[Agents SDK许可](https://github.com/openai/openai-agents-python/blob/36fa8f3e6324df11280f7156b1d105a25dfc718a/LICENSE) · [Evals许可](https://github.com/openai/evals/blob/8eac7a7de5215c907fbddc30efdaf316913eccdd/LICENSE.md)
