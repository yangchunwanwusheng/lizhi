# 规则差异选例

需求写着“超过100元免运费”，代码却在“满100元”时就免了。拿101元去测，两边都通过。这个工具替你找出那笔能看出差别的订单：100元。

它读一个单参数的Python函数、一条待核对的规则和几个已经通过的样例，给出一个两边答案不同的新输入。只按有限的语法做静态推演，不运行你给的代码，不联网，只用Python标准库。

## 马上试

```shell
cd services/jiuwen/rule-contrast/hub
python -B scripts/select_input.py references/shipping.json
```

```json
{"status": "proposal", "input": 100}
```

写法和限制见[使用说明](hub/SKILL.md)与[字段说明](hub/references/contract.md)。

## 目录

|位置|内容|
|---|---|
|`hub/`|openJiuwen Agentic Hub上[规则差异选例1.0.0](https://agentichub.openjiuwen.com/skills/f60bc99fe859422ebd8d5fe0aa67704b)的源码，拿出去就能单独用|
|`studio/`、`prepare_hub.py`|把产品里正在用的[选题函数](../../../backend/proofpilot/domain/counterfactual/contrast.py)单独拿出来跑，确认它不依赖后端|
|`test_rule_contrast_hub.py`|保证上架版和产品里的函数对同一道题选出同一个输入|

上架版比产品里的多两样：可以限定候选输入，可以同时显示两边的答案。

## 产品里哪一步用到它

面试时，候选人把函数的规则说了一遍，工作流先复述成一条规则请本人确认。[source_practice.py](../../../backend/proofpilot/domain/source_practice.py)里的`offer_rule_check`再用这个函数挑一个能分出对错的输入，请本人先猜，然后真的运行原函数对答案。

## 测试

```shell
uv --directory services/jiuwen run --locked pytest -q rule-contrast tests/unit/test_rule_contrast_skill.py
```
