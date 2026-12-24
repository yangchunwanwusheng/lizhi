# 执行与证据契约

## pytest JUnit XML入口

使用`scripts/review.py prior.json --junit report.xml`。预判JSON只含以下六个字段。

| 字段 | 含义 |
|---|---|
| receipt_id | 宿主为单次运行分配的唯一ID，重跑应换ID |
| prior_snapshot | 执行前冻结的检查范围，建议由代码版本、测试及输入、依赖和关键环境共同生成 |
| classname、name | 逐字匹配JUnit testcase的两个属性。参数化用例保留完整参数后缀 |
| predicted | 预期测试结果，取pass、fail或unknown |
| prior_verdict | 先前对预测的判断，取supported、contradicted或insufficient |

报告采用UTF-8，最大4MiB，根为无命名空间的testsuite或testsuites。目标testcase必须在全报告中恰有一个。其直接父testsuite下的properties要包含唯一的receipt_id和run_snapshot。后者是**执行方独立取得**的范围，不能机械复制prior_snapshot。参见[pytest示例](test_shipping.py)。接入真实CI时，应从执行器受信元数据提供这两个值，样例标识不能用于实际验收。仅支持遵循pytest结果标记的完整报告。没有这两项元数据的历史报告不能直接裁决。

| 输入情况 | 处理 |
|---|---|
| 目标项无失败或异常标记 | pass，忽略其他用例和套件总数 |
| 目标项只有一个failure | fail |
| skipped、error、重试扩展或混合状态 | unknown，运行不完整 |
| 同一用例出现多次，或没有目标项 | ambiguous_test或test_not_found，拒收 |
| 批次错配、元数据缺失或重复 | receipt_mismatch或missing_or_ambiguous_*，拒收 |
| 两份检查范围不一致或预判范围为空 | scope_mismatch，保留未决 |

## 宿主JSON入口

[示例](example.json)包含receipt_id、prior_snapshot、prior_verdict、predicted，以及run_snapshot、observed、authorized_receipt_ids和cited_ids。observed与predicted取值相同。已授权列表须只含本次ID，实际引用列表须包含该ID。不接受重复JSON键、额外字段或超过64KiB的输入。标识与范围最长256字符。

## 判定

检查范围一致且具备二值预测、二值观察和明确原判后，按下表复核。输出中的basis指预测与观察的关系，change指对原判的处置。

| 预测与实测 | 原先支持预测 | 原先否定预测 |
|---|---|---|
| 相同，matched | confirm | retract |
| 相反，refuted | retract | confirm |

`ok=true`表示已按规则处理，仍可能未决。将receipt_id与原记录关联后再使用结论。脚本不保存运行历史、不执行测试源码，也不验证宿主身份。
