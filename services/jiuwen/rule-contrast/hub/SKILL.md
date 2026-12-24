---
name: rule-contrast
display_name: 规则差异选例
description: 当需求和代码在现有样例上都说得通时，从允许的输入中找出能区分两者的反例。支持单参数Python函数、业务候选清单与两边的静态预测。适用于代码评审、测试设计、需求澄清和教学追问。只需Python标准库。
---

# 规则差异选例

需求写着“超过100元免运费”，代码却在“满100元”时就免运费。拿101元做测试，两边都会通过。哪一笔订单能让评审发现区别？

本工具读取一段受限Python函数、一个待核对的规则和少量已通过样例，找出一个双方预测不同的输入。默认只给输入，便于先请对方独立判断。需要给开发者写回归用例时，可同时显示两边的静态预测。

## 一分钟试用

在含本文件的目录运行。已验证Python 3.12，无第三方依赖，无需模型密钥。

```shell
python -B scripts/select_input.py references/shipping.json
python -B scripts/select_input.py references/status.json --show-outputs --explain
python -B references/test_examples.py
```

| 样例 | 还存在的分歧 | 程序选出的输入 |
|---|---|---|
| [订单](references/shipping.json) | 满100元与超过100元 | 100 |
| [重试策略](references/status.json) | 枚举可重试状态，或重试所有5xx | 500 |
| [名称匹配](references/names.json) | 是否区分大小写 | Admin |
| [闰年](references/example.json) | 世纪年如何处理 | 2100 |

## 换成自己的问题

1. 先确认用户有权提供源码和样例。保留原函数与候选说法的区别。只有单个结果、没有一般规则时，请对方先把条件说清楚。
2. 按[字段和限制](references/contract.md)准备本地JSON。业务限制明确时传入`candidates`，例如允许重试的HTTP状态码集合。工具不会在清单之外另选输入。
3. 执行`python -B scripts/select_input.py case.json`。出现`proposal`时先判断输入是否有业务意义。做教学追问时，先请对方预测，再按需用`--show-outputs`核对两种解释。
4. 向用户说明原样例遗漏了什么条件。若用于改代码，先由需求方确认预期，再把选出的输入写成独立回归测试。静态推演不代表真实执行结果。

## 何时停止

`unresolved`表示证据不足。已有样例与任一方冲突时，先处理原冲突。候选范围内没有新的区分输入时，保留未决，不能推断两条规则等价。退出码2表示输入格式或大小有误。其余运行错误应单独报告。

脚本仅在本地解释有限语法，不导入或执行用户提供的程序，不联网。静态预测以及建议输入可能含源码常量，未经许可不要公开。
