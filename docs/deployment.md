# 部署

先用Docker起起来，再看给别人用之前要做什么。不用Docker的装法在[快速开始](quickstart.md)。

## 用Docker启动

需要Docker Desktop，或者带Compose插件的Docker Engine。Compose要2.17或更新，用`docker compose version`看。

```bash
git clone https://github.com/yangchunwanwusheng/lizhi.git
cd lizhi
docker compose up -d --wait
```

打开 http://127.0.0.1:5175/ 。一共四个容器：

|容器|做什么|本机端口|换端口用的变量|
|---|---|---|---|
|`frontend`|页面|5175|`COMPOSE_WEB_PORT`|
|`api`|后端|8000|`COMPOSE_API_PORT`|
|`jiuwen`|openJiuwen工作流服务|8091|`COMPOSE_JIUWEN_PORT`|
|`postgres`|数据库|5433|`COMPOSE_POSTGRES_PORT`|

2026年12月24日在一台Windows电脑上实测（Docker Desktop，不配密钥）：不用缓存从零构建349秒；四个容器首次起来38秒，之后冷启动31秒；四个镜像共约2.6GB；空闲时四个容器共占约460MB内存。构建时间主要看网速，当天几次在4分38秒到9分03秒之间。25日在GitHub的Linux机器上，什么都没有的情况下一条命令起来用了148秒。

接上模型：把`.env.example`复制成`.env`，填`BASE_URL`、`API_KEY`、`MODEL`三项，再运行一次`docker compose up -d --wait`。

停止用`docker compose down`，账号和记录还在。加`-v`会连数据一起删。

更新到新版本：先`git pull`，再运行`docker compose up -d --build --wait`。少了`--build`，跑的还是旧镜像。旧数据能不能直接接着用没有专门测过，更新前先[备份](#5-备份以及撤回的材料不能跟着备份回来)。

### 下载慢或者连不上

默认从官方源下载。国内网络慢的话，构建之前设下面几个变量，或者写进`.env`：

|变量|换的是什么|默认值|国内可以用|
|---|---|---|---|
|`PYPI_INDEX`|Python包|`https://pypi.org/simple`|`https://pypi.tuna.tsinghua.edu.cn/simple`|
|`NPM_REGISTRY`|npm包|`https://registry.npmjs.org`|`https://registry.npmmirror.com`|
|`BASE_REGISTRY`|Docker基础镜像|`docker.io/library`|你信得过的Docker Hub镜像站，写到`/library`为止|

```powershell
$env:PYPI_INDEX='https://pypi.tuna.tsinghua.edu.cn/simple'; $env:NPM_REGISTRY='https://registry.npmmirror.com'
docker compose up -d --wait
```

```bash
PYPI_INDEX=https://pypi.tuna.tsinghua.edu.cn/simple NPM_REGISTRY=https://registry.npmmirror.com docker compose up -d --wait
```

换了源，版本和文件摘要仍以锁文件为准，对不上就装不上。

构建页面时还会从境外站点下载两份可选的模型文件：镜头观察用的，和旧版工作区本机听写用的。10秒连不上或3分钟下不完就跳过，只有用到它们的地方会提示没装。不想下载就设`WITH_LOCAL_OBSERVATIONS=0`和`WITH_LOCAL_VOICE=0`。

### 起不来的时候

|现象|怎么办|
|---|---|
|`port is already allocated`|端口被占了，用上表的变量换一个|
|卡在下载，或者提示连接超时|换下载源|
|提示`Cannot connect to proxy`或`Network is unreachable`|构建时报`Cannot connect to proxy`，通常是Docker把本机代理带进了构建。能直连下载源时，按下方命令只清空本次构建的代理。需要代理时，检查Docker Desktop的代理设置和`~/.docker/config.json`（Windows是`%USERPROFILE%\.docker\config.json`）里的`proxies`，确认地址可用。|
|某个容器`unhealthy`|`docker compose logs api`或`docker compose logs jiuwen`看最后几行|
|页面能开，提问像在念提纲|没配模型，或者没读到。打开`/api/system/ready`，`llm_configured`应为`true`，`workflow_state`应为`ready`|

只清空这次构建的代理，构建完成后再启动。

```bash
docker compose build --build-arg HTTP_PROXY= --build-arg HTTPS_PROXY= --build-arg http_proxy= --build-arg https_proxy=
docker compose up -d --wait
```

## 给别人用之前

默认配置是给一个人在自己电脑上用的：端口只绑在本机，用户代码在后端所在的机器上直接跑。给别人用之前，下面几件都要做。

### 1. 改掉默认口令

`docker-compose.yml`里有两个写在仓库里的默认值，谁都能看到：

|变量|默认值|
|---|---|
|`POSTGRES_PASSWORD`|`proofpilot_dev_pass`|
|`JIUWEN_SERVICE_TOKEN`|`dev-jiuwen-token-change-in-production-32b`|

在`.env`里各填一个随机值，至少32个字符：

```shell
python -c "import secrets; print(secrets.token_hex(32))"
```

`POSTGRES_PASSWORD`只在数据库第一次创建时生效。已经启动过的，要进数据库改，或者确认没有要留的数据后删掉卷重来。

`JWT_SECRET_KEY`也建议自己填。留空时会自动生成一份存在卷里，能用，但换机器时容易漏掉。

### 2. 换掉执行用户代码的方式

用户粘贴的代码会真的执行。`SANDBOX_MODE=local`是同一台机器上的子进程，有语法白名单、步数和时间上限，**但不是隔离边界**，只适合跑你自己的代码。

`SANDBOX_MODE=docker`时，每次执行开一个一次性容器：不联网、只读、去掉全部权限、限制内存和进程数。后端要能访问`/var/run/docker.sock`，而拿到这个套接字约等于拿到宿主机，所以这台机器上不要放别的东西。找不到Docker时会拒绝执行，不会退回本机子进程。

仓库里的`docker-compose.yml`固定用`local`：代码在后端容器里的子进程跑，不会另开一次性容器。给多人用时，叠加仓库里另一份配置：

```bash
docker pull python:3.12-slim
docker compose -f docker-compose.yml -f docker-compose.isolated.yml up -d --wait
```

Linux上先设`DOCKER_GID`，值是`stat -c %g /var/run/docker.sock`的输出，否则后端没权限开容器。用了国内镜像源的，`python:3.12-slim`换成实际拉下来的名字，写进`CHALLENGE_IMAGE`。

2026年12月25日在Windows的Docker Desktop上单独起后端容器测过：三段代码出的题和本机子进程完全一样，每次执行多约1秒；工作台交卷正常；容器里连不上网，写不了系统目录，看不到Docker套接字，内存超过256MB就被停掉；跑完没有残留。没有在Linux服务器上试过，也没有请人专门攻击过。

#### 在独立测试环境验证两人同时使用

选择没有真实用户、端口空闲的本机Docker环境。以下操作会创建两个临时测试账号、写入合成材料，并重启指定项目的API。请使用独立项目名，不要指向正在使用的服务。测试使用Python 3.11或更高版本的标准库。不要为这项测试配置付费模型。

```bash
docker compose -p lizhi-test -f docker-compose.yml -f docker-compose.isolated.yml up -d --build --wait
python scripts/check_isolated.py --restart-test-project lizhi-test
docker compose -p lizhi-test -f docker-compose.yml -f docker-compose.isolated.yml stop
```

脚本通过前端入口同时写入两份档案，完成文字面试、复盘、材料撤回、代码练习和对质。API重启前后分别核对快照和账号间的访问限制，并按容器ID检查判题任务从创建到销毁的完整事件。依赖本机Docker事件历史，测试期间避免其他高频容器任务。执行结束后数据仍保存在独立项目卷中。

隔离配置以Compose项目名标记任务。正常完成的容器立即清理。若服务意外中断，API每30秒检查一次，回收本项目中创建超过60秒且已经退出的判题容器，不强制停止运行中的容器。手动运行API时仅在设置`PROOFPILOT_RUNNER_INSTANCE`且使用`SANDBOX_MODE=docker`时启用后台清理。

2026年12月30日，在Windows的Docker Desktop Linux引擎上，双账号隔离与恢复测试通过。两次API重启至就绪分别用时7.5秒和6.1秒，各有8个一次性判题容器正常退出并回收。另用一个主动退出的空任务检查过后台回收。该次构建关闭了本机语音和观察模型下载。这些结果只覆盖本机双账号，未在独立Linux服务器做公网或高并发验收。

### 3. 加上HTTPS和入口控制

- 端口默认只绑在`127.0.0.1`。前面放一层反向代理，由它提供HTTPS。浏览器只在HTTPS或本机地址下允许用麦克风。
- 项目自带注册和登录，没有验证码、邮箱验证和按人限额。公开之前，在代理上加访问控制和限流。
- 模型费用由配置密钥的人承担，项目不设上限，先在供应商那里设好。

### 4. 只跑一个后端进程，或者按场次转发

“提前准备追问”的结果只在当前进程的内存里。要跑多个后端进程，就让同一场面试的请求总是到同一个进程，并让代理原样透传请求头`X-Require-Prepared`和响应头`X-Preparation-State`。

### 5. 备份，以及撤回的材料不能跟着备份回来

用户撤回一份材料后，如果从旧备份恢复，那份材料会重新出现。撤权日志用来防这件事：它单独存放，不跟数据库一起回滚，启动时按它再删一遍。

只在全新安装时创建一次：

```shell
cd backend
uv run --locked python -m proofpilot.domain.revocations /path/to/withdrawals.sqlite
```

然后把`PROOFPILOT_REVOCATION_JOURNAL`设成这个文件的绝对路径。已有的日志不能重新创建，那等于忘掉所有撤回。

在Docker里，日志放在单独的数据卷`/journal`，不跟数据库的卷混在一起。下面用Bash写。Windows请用Git Bash，并先运行`export MSYS_NO_PATHCONV=1`；Windows PowerShell 5.1的`>`会写坏备份文件。

全新安装、启动之后，先建日志：

```bash
docker compose exec -T api /app/.venv/bin/python -m proofpilot.domain.revocations /journal/withdrawals.sqlite
```

再在`.env`里写上`COMPOSE_REVOCATION_JOURNAL=/journal/withdrawals.sqlite`，让后端重新读配置：

```bash
docker compose up -d --wait api
```

备份数据库：

```bash
docker compose exec -T postgres pg_dump -U proofpilot -Fc proofpilot > backup.dump
```

恢复。它会先删掉现在的库，动手前确认`backup.dump`是要的那份：

```bash
docker compose stop api
docker compose exec -T postgres dropdb -U proofpilot --force proofpilot
docker compose exec -T postgres createdb -U proofpilot proofpilot
docker compose exec -T postgres pg_restore -U proofpilot -d proofpilot --exit-on-error < backup.dump
docker compose up -d --wait api
```

2026年12月24日照这几步演练过：备份之后撤回一份材料、删掉一场面试，再恢复旧备份。

|怎么恢复|结果|
|---|---|
|不带撤权日志|已撤回的材料会回来|
|带上撤权日志|已撤回的材料没有回来|
|开了保护，日志文件却丢了|后端拒绝启动，报“撤权日志缺失”。把原来的日志放回去再启动|

`docker compose down -v`会连日志的卷一起删。

## 把试看页放到网上

试看页是一组静态文件：一场录好的面试，加几段提前跑好的代码，不用安装就能看，也不花服务器和模型的钱。只有仓库管理员能放，不点就不会发布。

1. 仓库的Settings里打开Pages，Source选GitHub Actions。只用设一次。
2. 打开Actions，左边选“试看页”，点Run workflow。跑完后，“发布”那一步会显示网址。
3. 在`README.md`最上面那排链接的最前面加一个“先试看”，链接到这个网址，`README.en.md`同样加上。

页面改了要再点一次才会更新。想先在自己电脑上看：在`frontend`目录运行`npm run build:site`，再运行`npx vite preview --config vite.site.config.ts`。

## 可选的联网功能

招聘网页读不出来时，可以改用联网搜索，默认关闭。`STUDIO_WEB_SEARCH=1`打开，`STUDIO_WEB_SEARCH_LIMIT`是每个投递最多搜几次。每次都要本人确认，按次收费。

其余变量的说明都写在[.env.example](../.env.example)里。
