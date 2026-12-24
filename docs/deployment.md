# 部署

默认配置是给一个人在自己电脑上用的：只监听本机，用SQLite，用户代码在本机子进程里跑。给别人用之前，下面几件都要做。

## 1. 改掉默认口令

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

## 2. 换掉执行用户代码的方式

用户粘贴的代码会真的执行。`SANDBOX_MODE=local`是同一台机器上的子进程，有语法白名单、步数和时间上限，**但不是隔离边界**，只适合跑你自己的代码。

`SANDBOX_MODE=docker`时，每次执行开一个一次性容器：不联网、只读、去掉全部权限、限制内存和进程数。后端要能访问`/var/run/docker.sock`，而拿到这个套接字约等于拿到宿主机，所以这台机器上不要放别的东西。找不到Docker时会拒绝执行，不会退回本机子进程。

仓库里的Compose文件固定用`local`，只用来联调。

## 3. 加上HTTPS和入口控制

- 端口默认只绑在`127.0.0.1`。前面放一层反向代理，由它提供HTTPS。浏览器只在HTTPS或本机地址下允许用麦克风。
- 项目自带注册和登录，没有验证码、邮箱验证和按人限额。公开之前，在代理上加访问控制和限流。
- 模型费用由配置密钥的人承担，项目不设上限，先在供应商那里设好。

## 4. 只跑一个后端进程，或者按场次转发

“提前准备追问”的结果只在当前进程的内存里。要跑多个后端进程，就让同一场面试的请求总是到同一个进程，并让代理原样透传请求头`X-Require-Prepared`和响应头`X-Preparation-State`。

## 5. 备份，以及撤回的材料不能跟着备份回来

用户撤回一份材料后，如果从旧备份恢复，那份材料会重新出现。撤权日志用来防这件事：它单独存放，不跟数据库一起回滚，启动时按它再删一遍。

只在全新安装时创建一次：

```shell
cd backend
uv run --locked python -m proofpilot.domain.revocations /path/to/withdrawals.sqlite
```

然后把`PROOFPILOT_REVOCATION_JOURNAL`设成这个文件的绝对路径。已有的日志不能重新创建，那等于忘掉所有撤回。

## 可选的联网功能

招聘网页读不出来时，可以改用联网搜索，默认关闭。`STUDIO_WEB_SEARCH=1`打开，`STUDIO_WEB_SEARCH_LIMIT`是每个投递最多搜几次。每次都要本人确认，按次收费。

其余变量的说明都写在[.env.example](../.env.example)里。
