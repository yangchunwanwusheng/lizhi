# 工作台 v2 官方评测与自定义调试

状态：implemented
类型：feature
Owner：backend/proofpilot/domain/workbench.py

## 问题

候选人需要在面试中多次调试，区分执行失败、部分通过和全部通过。回场和历史列表需要复现提交时的成绩，且不能显示隐藏输入、预期值或执行堆栈。

## 决策

### 官方评测与回场

[工作台服务](../../../../backend/proofpilot/domain/workbench.py) 将完成的判分映射为 AC 或 WA，将源码错误、运行错误、超时和非法输出映射为 CE、RE、TLE 和 OLE。总数包含运行时生成的边界用例。判分前失败时通过数为零，公开样例标记 `not_run`，隐藏样例仅提供统计。

正式提交重新执行登记版本的官方用例，顶层和 `run_result` 同时保存判定、通过数和总数。旧记录优先使用已保存的公开结果和隐藏统计，提前失败时按登记版本补足总数。回读不执行源码也不改写记录，跳过不产生成绩。

### 自定义调试与公开样例

仅 [run 路由](../../../../backend/proofpilot/api/routers/workbench.py) 解析 `custom_cases`。省略或传 null 时运行官方用例，否则仅执行传入的 1–5 条位置参数，紧凑 UTF-8 JSON 最多 8,192 字节。显式空期望参与比较，省略期望只展示结果。全部省略且成功时返回 OK 和 0/0。比较原值后将预览限制为 2,000 字符。

[沙盒](../../../../backend/proofpilot/domain/sandbox_runner.py) 使用受限函数和隔离子进程，Docker 模式禁网。脚本从标准输入读取，整个结果数组编码后上限为 32,000 字节。调试沿用场次、模式和终态检查，不写作答。普通 Python 题缺少公开标记时仅公开第一例，独立认证仍走原入口。

## 替代方案与后果

复用调试结果作为正式成绩会让自选输入影响评测，回场重新跑题则可能因随机边界变化而改变成绩。分别执行并保存官方结果需要额外一次执行，但能保证回执重放一致。

## 验证

[HTTP 测试](../../../../backend/tests/integration/test_workbench_api.py) 覆盖两种数据库、真实调试和正式提交；[领域测试](../../../../backend/tests/unit/proofpilot/test_workbench_domain.py) 覆盖历史版本、样例可见性和输出字节边界。
