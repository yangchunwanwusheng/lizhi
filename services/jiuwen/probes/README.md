# 探针

改依赖版本之前，先单独确认SDK的行为和我们以为的一样。这里的脚本就干这个，产品运行时不会用到。都不调用模型，不联网，用的是编出来的数据。

在仓库根目录运行：

|脚本|确认什么|怎么跑|
|---|---|---|
|`receipt_review_example.py`|执行回执复核在真实的`Runner`里，六种情况各给出该给的结论|`uv --directory services/jiuwen run --locked python -X utf8 probes/receipt_review_example.py`|
|`verify_memory_scope.py`|SDK的消息存储按用户、投递和场次隔离，清掉一个投递不影响别的|`uv --directory services/jiuwen run --locked --with aiosqlite python -X utf8 probes/verify_memory_scope.py`|
|`verify_opaque_ids.py`|[片段编号补丁](../patches/README.md)打上之后，抄错的编号会被拒绝，抄对的照常提交|见下|

前两个正常时，最后几行是JSON，结果都对得上；不对会直接报错退出。SDK启动时会先打印一些日志，可以不看。

`receipt_review_example.py`还会被打包进[执行回执复核](../receipt-review/README.md)，作为安装后的示例命令。

## 验证补丁

先按补丁的说明检出deepsearch。打补丁之前，把原来的`codesearch/openjiuwen_codesearch/algorithm/search_tools/memory_tools.py`另存一份，再打补丁，然后：

```bash
export PP_ORIGINAL_MEMORY_TOOLS=/path/to/original_memory_tools.py
export PYTHONPATH=/path/to/deepsearch/codesearch:/path/to/deepsearch/base
uv --directory services/jiuwen run --locked python -X utf8 probes/verify_opaque_ids.py
```

Windows上`PYTHONPATH`里两个路径用分号隔开。两项都通过，说明原来的代码会放过抄错的编号，打过补丁的不会。

## 依赖清单

`constraints-linux-py312.txt`是给上一级`community_probe.py`用的：它拿真实的CodeSearch、Milvus和模型跑一次搜索，要另装依赖、另起Milvus，还会产生模型费用。产品没有用到CodeSearch，一般不需要跑。
