# 运行回执输入契约

示例见[example.json](example.json)。输入上限64KiB，顶层字段固定。

| 字段 | 取值与职责 |
|---|---|
| prior_verdict | 执行前对预测的判断，supported、contradicted或insufficient |
| predicted | 执行前冻结的预测，pass、fail或unknown |
| observed | 执行器报告，pass、fail或unknown。超时、环境错误、无结果为unknown |
| prior_snapshot、run_snapshot | 宿主生成的范围摘要，覆盖源码、输入、测试、依赖与运行环境。缺失时传空字符串 |
| receipt_id | 可信执行记录ID |
| authorized_receipt_ids | 宿主已授权读取的唯一运行回执列表 |
| cited_ids | 通过授权和引用检查的实际引用列表，须包含该回执 |

本组件只核对一条有限结论。示例中预测通过，原判否定，同条件实际通过，所以返回retract。若另换了文件版本，返回unresolved。回执错配会返回错误。以人工伪造的完整JSON运行只能演示规则，不能证明回执真实。
