# jiuwen-receipt-review

在openJiuwen工作流中，用执行回执复核之前对一条二值预测的判断。适用于代码训练、数据校验和批处理验收。组件无需模型密钥、业务数据库或网络服务。依赖安装需要包源或已准备好的离线包。

## 安装与复演

使用Python 3.12。解压源码发行包后，在源码目录运行以下命令。

```shell
python -m pip install .
python -m unittest test_component
jiuwen-receipt-demo
```

也可用`python -m pip install jiuwen_receipt_review-0.1.0-py3-none-any.whl`安装已构建的wheel。示例调用真实Runner，使用合成事实覆盖撤回、确认、跨版本、运行缺失、预测未定和错配回执。每条JSON含expected、actual和result，出现不一致时命令以非零码退出。

## 接入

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
| checked | 服务端已校验的对象，ok为布尔值。为真时payload.evidence_ids须为引用列表，可带previous_change作为原拟议结论。为假时原错误原样传递。 |
| receipt_ids | 宿主提供的唯一受信执行回执ID列表，例如["r1"]。 |
| comparison | 运行前冻结的predicted和执行器产出的observed，各取pass、fail或unknown。receipt_id须与唯一授权且已引用的回执一致。 |
| prior_verdict | 历史对预测的判断，取supported、contradicted或insufficient。 |
| prior_snapshot、run_snapshot | 宿主生成的不可变范围摘要，须覆盖源码、输入、检查条件和影响结果的运行环境。两者非空且一致才允许裁决。 |

输出verdict.ok为假时不得应用结果。为真时payload.previous_change为retract、confirm或unresolved，receipt_review.basis说明依据，workflow_previous_change保留节点前意见。例：事先预测构建能通过，原判否定，执行结果通过，同范围返回retract。若更换版本，只返回unresolved。

宿主负责身份认证、回执真实性、字段类型、跨场隔离、事务幂等和权限校验。不得从模型输出或前端自报生成受信运行事实。组件仅裁决冻结预测，无权推断测试集之外的正确性。上游依赖锁定已验证版本，未经验证的SDK版本请先复测工作流执行和释放。

本项目采用Apache-2.0许可证。它是独立社区组件，未获得上游官方认证。
