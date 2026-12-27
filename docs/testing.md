# 测试

测试不需要密钥，也不会调用付费模型。先关掉`.env`的读取，免得测试用到你自己的密钥和数据库：

```powershell
$env:PYTHON_DOTENV_DISABLED='1'
```

```bash
export PYTHON_DOTENV_DISABLED=1
```

## 12月27日的回归结果

2026年12月27日，在Windows上以[本次测试的代码](https://github.com/yangchunwanwusheng/lizhi/commit/ad06837593b5d27520d517a8c73800cebaafcd4c)运行四套测试。后端使用Python3.13，工作流使用Python3.12，数据库用例使用一次性PostgreSQL16的8个空库。以下是本机结果，不与[GitHub的10个作业](https://github.com/yangchunwanwusheng/lizhi/actions/runs/52085521121)重复相加。

|范围|通过|失败|跳过|跳过原因|
|---|---:|---:|---:|---|
|后端|4404|0|3|1项需要Windows没有的`resource`，另2项没有可指定的项目|
|工作流|476|0|3|需要显式开启真实模型合同测试，本轮未开启|
|执行引擎|698|0|0|无|
|前端单测|283|0|0|无|
|合计|5861|0|6|共5867项，不重复计入子测试|

生产构建另行通过。构建器提示部分分块压缩后超过500KB。另在本机Edge对当场对质做过离线页面走查，包括窄屏、显示执行行和再考。接入真实模型的连续运行另见[稳定性记录](../benchmarks/stability/README.md)，不能替代跳过的3项合同测试。

[连续使用与重启](../benchmarks/stability/README.md)另有两组记录。接入真实模型时635次请求0失败，离线容器环境1280次请求0失败。两组均为脚本驱动的合成用户。

## 改了哪里跑哪里

都在仓库根目录执行：

|改了|跑|
|---|---|
|引擎|`uv --directory packages/mindiff run --locked pytest -q`|
|后端|`uv --directory backend run --locked --extra dev pytest -q`|
|工作流服务|`uv --directory services/jiuwen run --locked pytest -q`|
|WorkSwarm小组|在`integrations/workswarm`里：`uv run --no-project --python 3.12 --prerelease=allow --with 'openjiuwen[observability]==0.1.22' --with pytest python -m pytest -q tests`|
|页面|`npm --prefix frontend run build`，再到`frontend`里跑`node --test tests/*.test.mjs`|

后端全量耗时受机器负载影响。平时可按改动选择相关测试。

```shell
uv --directory backend run --locked --extra dev pytest -q tests/integration/test_mind_http.py
```

引擎的改动会影响后端和工作流服务，三边都要跑。引擎或示例改了，不用安装的试看页也要重新导出数据，六到十来分钟。忘了的话，`test_site_decks.py`会提醒：

```shell
uv --directory backend run --locked python ../scripts/export_site.py
```

改过的Python文件顺手查一下格式：

```shell
uv --directory backend run --locked --extra dev ruff check proofpilot/domain/mind.py
```

## 会跳过的用例

- 需要PostgreSQL的用例，没配对应的变量就跳过，不报错。要跑它们，给`WORKBENCH_TEST_POSTGRES_URL`、`PP_TEST_CHALLENGE_DB`、`LIZHI_COACH_TEST_DB`、`PROOFPILOT_MEMORY_TEST_DATABASE`、`PROOFPILOT_REVIEW_TEST_DATABASE`、`LIZHI_RETEST_TEST_DB`、`LIZHI_SESSIONS_TEST_DB`、`TEST_TAKEOVER_POSTGRES_URL`各配一个空库，不要指向有数据的库。
- 真实模型的用例默认跳过，设`PROOFPILOT_REAL_MODEL_TESTS=1`才跑，会产生费用。
- 限制子进程资源的用例只在Linux和macOS上跑。

看跳过了哪些，加`-rs`。

## 浏览器用例

`frontend/tests/product*.mjs`和`workbench.mjs`会打开真浏览器，走一遍真实页面。默认用本机的Edge。

先启动一个专门用来测试的实例，不接模型，用单独的数据库。会读到`.env`的话，把密钥清掉：

```powershell
$env:STUDIO_PORT='19113'; $env:STUDIO_WORKFLOW_PORT='19114'
$env:DATABASE_URL='sqlite+aiosqlite:///./data/qa-only.db'
$env:BASE_URL=''; $env:API_KEY=''; $env:MODEL=''; $env:DASHSCOPE_API_KEY=''
.\backend\.venv\Scripts\python.exe -X utf8 .\scripts\studio.py
```

再开一个终端：

```powershell
cd frontend
$env:PRODUCT_URL='http://127.0.0.1:19113/'
node tests/product-mind.mjs
```

|脚本|走的是|
|---|---|
|`product-mind`、`product-duel`、`product-echo`|三个体验|
|`product-sample`|录好的那场面试，不接模型也能看完，核对过的那句当场再跑一遍|
|`site-walk`|不用安装的试看页。先`npm run build:site`，不用启动后端，它自己起一个静态服务|
|`product`、`product-account`、`product-targets`|准备材料、切换投递、注册、暂停后继续|
|`product-modules`、`workbench`|调整环节、代码题、交卷和回场|
|`product-review`、`product-questions`、`product-source`|复盘、反问清单、源码题|
|`product-startup`、`product-style`、`product-mobile`|冷启动、字体和窄屏|

`product-echo`要接上模型才能走完。其余少数脚本要开Vite，跑之前看文件开头的说明。用假设备的语音用例不能代替真人和真麦克风。

## 自动检查

推送到main、提交PR或手动触发时，[GitHub Actions](../.github/workflows/tests.yml)会跑引擎、后端、工作流服务、WorkSwarm小组和页面的测试，再用Docker把整套启动一遍，不需要任何密钥。引擎和小组在Windows和Ubuntu上各跑一遍。后端另配一个PostgreSQL，把上面说的会跳过的数据库用例也跑了。
