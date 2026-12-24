# CodeSearch片段编号补丁

**这是什么。** openJiuwen的[CodeSearch](https://github.com/openJiuwen-ai/deepsearch)让模型从搜到的代码片段里挑几个提交。片段编号是18位左右的整数，模型抄写时可能抄错末几位。原来的代码不检查编号在不在，抄错了也照样提交，后面就找不到对应的片段。

补丁做两件事：编号改用字符串传给模型；提交和删除之前，逐个核对它在不在已保存的片段里，不在就告诉模型重抄，不猜一个相近的。

**什么时候用。** 你自己在用CodeSearch，并且碰到过“提交成功但结果是空的”。砺知的产品不依赖CodeSearch，跑砺知不需要这个补丁。

**怎么用。** 补丁对应deepsearch的`bd4edf738ad941437ad503cb5c996857acc9620b`。2026年12月24日核对时，上游默认分支仍是这个提交。

```shell
git clone https://github.com/openJiuwen-ai/deepsearch.git
cd deepsearch
git checkout bd4edf738ad941437ad503cb5c996857acc9620b
git apply --check /path/to/codesearch-opaque-ids.patch
git apply /path/to/codesearch-opaque-ids.patch
```

撤销用`git apply --reverse`。怎么验证它有效，见[probes](../probes/README.md)里的`verify_opaque_ids.py`。

上游代码的版权和许可（Apache-2.0）不变。
