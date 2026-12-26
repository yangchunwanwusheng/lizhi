# 参与贡献

谢谢你愿意花时间。Issue和PR用中文、英文都可以。

## 最有用的几种帮忙

**告诉我们哪一次判错了。** 你明明懂，它说你错了，或者反过来。用“判错了”模板，附上那段函数、你的回答和它的结论。去掉公司代码和个人信息，缩到能重现就行。

**写一条新的误解规则。** 你见过别人（或自己）反复看错的一种写法，可以写成规则。怎么写、怎么检验，见[mindiff的说明](packages/mindiff/README.md)。规则收不收由检验结果定：换到别的代码里也成立，并且不冤枉看懂了的人。收下的放在[packages/mindiff/rules](packages/mindiff/rules/README.md)，署你的名字。

**给一个它问不了的函数。** 它说“问不出什么”，但你觉得值得问，把函数贴过来。

改文档错字、补一个没说清的步骤，也很欢迎，直接提PR。

## 第一次来，从哪里下手

下面几件不用读懂整个仓库，也不用密钥，除非另外写明：

|做什么|要准备什么|做完交什么|
|---|---|---|
|写一条误解规则|Python 3.11或更新，只看[mindiff的说明](packages/mindiff/README.md#写一条误解规则)|照[样例](packages/mindiff/rules/README.md)放一个目录，附上`mindiff learn`的输出|
|在Linux上试[合并前猜一遍](integrations/guess-before-merge/README.md)|Linux，Python 3.11或更新|测试结果，还有把说明里“Linux没试过”改掉|
|在macOS上照[快速开始](docs/quickstart.md)装一遍|macOS|用了多久、卡在哪，顺手改说明|
|试一家别的模型服务|一把兼容OpenAI接口的密钥，会花一点钱|哪家、什么型号、面试和复盘能不能走完|

GitHub上标着[good first issue](https://github.com/yangchunwanwusheng/lizhi/labels/good%20first%20issue)的也适合第一次来。更大的事见[路线图](docs/roadmap.md)。

## 改代码

1. 按[快速开始](docs/quickstart.md)跑起来。
2. 大的改动先开Issue说一声，免得白做。
3. 从`main`拉分支，一个PR只做一件事。
4. 修缺陷时，先写一个能重现它的测试。
5. 按[测试](docs/testing.md)里的表，跑改动影响到的部分。不需要密钥。
6. 提PR，写清改了什么、为什么、怎么验证的。没验证的也写上。

改之前看一眼[架构](docs/architecture.md)里“不能破的规矩”。最常碰到的两条：对错由执行结果定，不由模型定；没接模型时页面也要能用，并且说清楚现在看到的是什么。

## 几个约定

- 后端和工作流服务是两套虚拟环境，依赖改了要更新各自的`uv.lock`。
- 界面文字用短句，说人话，不写“智能”“赋能”这类词。
- 新增依赖、图片、语料，要写明来源和许可。
- 不提交密钥、真实简历、录音和别人的代码。

提交PR表示你同意按[Apache-2.0](LICENSE)授权你的改动。参与时请遵守[行为准则](CODE_OF_CONDUCT.md)。
