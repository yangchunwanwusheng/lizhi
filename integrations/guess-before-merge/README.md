# 合并前猜一遍

智能体替你写好一个函数，你点了同意，其实没细看。合并之前，它请你猜几道题，一般两到五道：遇到这种情况，这个函数会怎样？猜完和真实运行的结果对照，告诉你哪一行和你想的不一样。都猜对了，就说问到的这几种情况你想的和代码一样。

## 先看效果

需要Python 3.11或更新，不用装别的包。在这个目录运行：

```shell
python scripts/guess.py start references/example.py::call_model --session try.json
python scripts/guess.py answer A --session try.json
```

第二条一共运行三次，也就是一直答A，记成“出错就重试”。最后的`say`开头是：

```text
差在`example.py`第9行。

- 你以为：任何异常都会在这里被接住
- 实际：只接住`TimeoutError`，其他异常直接抛出
```

看完运行`python scripts/guess.py stop --session try.json`删掉进度。输出是给智能体读的JSON，平时不用自己敲命令。

## 装进智能体

先打包，再把`dist/guess-before-merge`文件夹装进去：

```shell
python build.py
```

|装到哪里|怎么装|试过吗|
|---|---|---|
|WorkSwarm 0.2.10|技能页导入文件夹，或者上传`dist/guess-before-merge.zip`|只用它自带的导入检查过文件夹和zip，没有在里面真的用过|
|别的能装技能的智能体|文件夹放进它读技能的目录|没试过|

装好以后说“合并前考考我”。命令行在Windows 11的Python 3.11到3.14上试过，Linux没试过。

## 用之前要知道

- **它会在本机的子进程里真的运行这个函数，不是隔离边界。** 来路不明的代码先放进断网的容器，做法见[引擎说明](../../packages/mindiff/README.md#换成自己的沙箱)。
- **它会说错。** 拿没见过的公开仓库试同一个引擎出题，四批都有说错的：20个函数里3个，20个里7个，最近两批都是15个里4个。多半是漏写了条件，或者安排了现实里不会发生的情形，见[逐条清单](../../benchmarks/unseen_repos/README.md)。
- **对得上不等于全懂。** 它最多问七道，有的记错不会被问到，也会说成对得上。用程序扮演记错的人试过，确实有这种情况。没有拿真人试过。
- 只支持Python，一次问一个函数。进度存在系统临时目录，不往你的仓库里写东西。

## 测试

```shell
python -m unittest discover -s tests
```

不联网，约两分钟。Skill的说明在[SKILL.md](SKILL.md)，引擎在[packages/mindiff](../../packages/mindiff/README.md)，打包时才拷进来。许可证是Apache-2.0。
