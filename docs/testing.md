# 测试

测试不需要密钥，也不会调用付费模型。先关掉`.env`的读取，免得测试用到你自己的密钥和数据库：

```powershell
$env:PYTHON_DOTENV_DISABLED='1'
```

```bash
export PYTHON_DOTENV_DISABLED=1
```

## 改了哪里跑哪里

都在仓库根目录执行：

|改了|跑|
|---|---|
|引擎|`uv --directory packages/mindiff run --locked pytest -q`|
|后端|`uv --directory backend run --locked --extra dev pytest -q`|
|工作流服务|`uv --directory services/jiuwen run --locked pytest -q`|
|WorkSwarm小组|在`integrations/workswarm`里：`uv run --no-project --python 3.12 --prerelease=allow --with 'openjiuwen[observability]==0.1.22' --with pytest python -m pytest -q tests`|
|页面|`npm --prefix frontend run build`，再到`frontend`里跑`node --test tests/*.test.mjs`|

后端全量要十几分钟，平时只跑相关的：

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

推送和提PR时，[GitHub Actions](../.github/workflows/tests.yml)会跑引擎、后端、工作流服务、WorkSwarm小组和页面的测试，再用Docker把整套启动一遍，不需要任何密钥。引擎和小组在Windows和Ubuntu上各跑一遍。后端另配一个PostgreSQL，把上面说的会跳过的数据库用例也跑了。
