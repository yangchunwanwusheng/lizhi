# 执行回执复核

你先说“这个测试过不了”，后来它过了。该不该收回这句话？先看三件事：是不是同一次运行、同一条用例、同一个版本。三样都对得上才改判，差一样就保留未决。

这里有两种用法，核心是同一个openJiuwen工作流节点`ReceiptReview`，不需要模型密钥。

|位置|内容|
|---|---|
|`hub/`|openJiuwen Agentic Hub上[执行回执复核1.0.0](https://agentichub.openjiuwen.com/skills/41d35f206ceb4ac382aeceddb9c2c51f)的源码，可以直接读pytest的JUnit报告|
|`prepare.py`、`pyproject.toml`、`contract_checks.py`|把节点打成可以安装的Python包，接进自己的工作流|
|`test_receipt_review_hub.py`|保证上架版的节点和[产品工作流里的那份](../workflows/receipt_review.py)一致，并照说明书跑一遍|

## 马上试

```shell
uv --directory services/jiuwen sync --locked
cd services/jiuwen/receipt-review/hub
uv run --project ../.. python -X utf8 -B scripts/review.py references/prior.json --junit references/example.xml
```

示例报告里有两个同名测试，一个过了，一个没过。工具只认指定的那条，返回`"change": "retract"`，意思是收回原来的判断。写法见[使用说明](hub/SKILL.md)与[字段说明](hub/references/contract.md)。

## 产品里哪一步用到它

讲自己的源码时，候选人先押结果，程序再真的运行。面试官之前对这个押注下过判断的，由[工作流](../workflows/graphs.py)里的`receipt_review`节点拿运行回执复核一次，该撤回的撤回，页面上能看到依据是哪一次运行。

## 装成Python包

在仓库根目录生成源码包，目标目录要是新的。

```shell
python services/jiuwen/receipt-review/prepare.py build/receipt-review
```

在生成的目录里用Python 3.12安装，再跑自带检查。

```shell
python -m pip install .
python -m unittest test_component
jiuwen-receipt-demo
```

## 接进自己的工作流

```python
from jiuwen_receipt_review import ReceiptReview

flow.add_workflow_comp(
    "review", ReceiptReview(),
    inputs_schema={
        "checked": "${check.verdict}",
        "receipt_ids": "${receipt_ids}",
        "comparison": "${run_comparison}",
        "prior_verdict": "${prior_verdict}",
        "prior_snapshot": "${prior_snapshot}",
        "run_snapshot": "${run_snapshot}",
    },
    outputs_schema={"verdict": "${verdict}"},
)
```

在授权、读取、引用校验节点check与下游消费方之间连接review。完整的起止节点、注册和会话释放见源码的demo.py。

| 输入 | 含义 |
|---|---|
| checked | 服务端已校验的对象，ok为布尔值。为真时payload.evidence_ids须为引用列表，可带previous_change作为原先打算给的结论。为假时原错误原样传递。 |
| receipt_ids | 宿主提供的唯一受信执行回执ID列表，例如["r1"]。 |
| comparison | 运行前冻结的predicted和执行器产出的observed，各取pass、fail或unknown。receipt_id须与唯一授权且已引用的回执一致。 |
| prior_verdict | 历史对预测的判断，取supported、contradicted或insufficient。 |
| prior_snapshot、run_snapshot | 宿主生成的不可变范围摘要，须覆盖源码、输入、检查条件和影响结果的运行环境。两者非空且一致才允许裁决。 |

输出verdict.ok为假时不得应用结果。为真时payload.previous_change为retract、confirm或unresolved，receipt_review.basis说明依据，workflow_previous_change保留节点前意见。例：事先预测构建能通过，原判否定，执行结果通过，同范围返回retract。若更换版本，只返回unresolved。

宿主负责身份认证、回执真实性、字段类型、跨场隔离、事务幂等和权限校验。不得从模型输出或前端自报生成受信运行事实。组件仅裁决冻结预测，无权推断测试集之外的正确性。上游依赖锁定已验证版本，未经验证的SDK版本请先复测工作流执行和释放。

本项目采用Apache-2.0许可证。它是独立社区组件，未获得上游官方认证。
