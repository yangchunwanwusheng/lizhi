---
name: execution-receipt-review
display_name: 执行回执复核
description: 当Agent的判断与测试报告冲突时，用openJiuwen工作流核对运行批次、用例和代码版本，决定是否撤回原判。可直接读取带运行标识的pytest JUnit XML，也接受宿主导出的JSON。适合CI复盘、代码练习和自动验收。
---

# 执行回执复核

一次构建里有两个同名测试。运费模块的测试通过了，折扣模块的测试失败了。Agent先前判断“满100元免运费的测试不会通过”。能用整次构建的红灯维持这个判断吗？

先找对运行批次、用例和版本，再决定是否改判。随包的[示例报告](references/example.xml)包含这两个同名测试。工具精确匹配运费模块，返回`retract`。如果实际运行的是另一个版本，则返回`unresolved`。

## 试用

在含本文件的目录使用Python 3.12独立环境。安装依赖后，本地复核无需模型或API密钥。脚本通过openJiuwen Runner执行工作流，标准输出为单条JSON，框架日志在标准错误流。首次导入SDK可能需要数秒。

```shell
python -m pip install -r requirements.txt
python -X utf8 -B scripts/review.py references/prior.json --junit references/example.xml
```

示例中，预测为通过，原判否定该预测，实测通过。检查返回的`ok=true`、`observed=pass`、`basis=matched`与`change=retract`。只想先检查报告解析器时，用`python -B references/test_adapter.py`，仅需标准库。

## 对接自己的测试

1. 在运行前保存[预判记录](references/prior.json)。确定唯一的运行ID、用例的完整类名与名称、检查范围摘要、预测和原判。原判指对预测的评价，不能从结果倒填。
2. 由可信CI生成JUnit报告，在目标用例所属的testsuite里记录`receipt_id`和`run_snapshot`。必须使用本次实际运行环境的摘要。报告包含日志时只保留必要字段，先核实读取权限。
3. 将上面的两条路径替换为自己的文件。原始记录已由宿主校验时，也可以直接运行`python -X utf8 -B scripts/review.py references/example.json`。参见[字段和错误处理](references/contract.md)。

要看真实pytest输出，在已安装pytest的环境中从本目录执行。测试文件只使用随包的免运费函数，输出位置请选一个尚不存在的文件名。

```shell
cd references
python -m pytest -q -p no:cacheprovider --junitxml=shipping-run.xml test_shipping.py
python -X utf8 -B ../scripts/review.py prior.json --junit shipping-run.xml
```

## 如何回复

- `confirm`维持原判。预测与观察相反时，原先否定预测的判断也可能得到确认。
- `retract`撤回原判。说明具体哪句话被哪次运行的哪条结果推翻。
- `unresolved`保留未决。列明缺少的证据，例如版本不符、用例跳过或未曾作出二值预测。
- 退出码2表示记录被拒收。先查`reason`，不改评分。其他非零退出视为运行故障。

只复核指定用例。一次通过不能证明全部实现正确。宿主负责鉴权、运行结果真实性、摘要和先后顺序。不要接受由待验证者自行构造的报告作为可信事实，不自动发布、修改评分或重跑代码。
