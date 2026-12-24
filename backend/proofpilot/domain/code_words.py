"""口头说的中文和代码里的英文标识对不上字。这里把常见的编程说法对到代码里通常怎么写，只用来在同一个项目里挑片段。

表里只有通用词，不收任何项目自己的叫法；对不上就回到原来的按字比较。
"""

import re

_WORDS = """
文件 file path open read write
读取 read load fetch get
写入 write insert save put update
保存 save store persist write
删除 delete remove drop pop
清理 clean clear purge remove delete
查询 query select find search
插入 insert add append
更新 update set modify
表头 header head columns
字段 field column key
表 table
格式 format schema parse
解析 parse split decode
切分 split chunk segment
断开 split break close match
合并 merge join combine concat
排序 sort order rank
名次 rank place position order
去重 dedupe unique distinct seen
分数 score weight
阈值 threshold limit min
分数线 threshold score
抛 raise throw error exception
报错 error exception raise fail
异常 error exception raise
失败 fail error retry
重试 retry tries attempt
超时 timeout deadline limit wait
等待 wait sleep delay poll
间隔 gap interval delay sleep
限流 limit rate throttle
事务 transaction commit rollback begin
回滚 rollback transaction
提交 commit submit
锁 lock mutex acquire
并发 lock async thread concurrent
队列 queue enqueue push
消息 message event queue
缓存 cache ttl expire
过期 expire ttl
版本 version
配置 config settings
权限 permission auth role
登录 login auth session
编号 id key number
单号 id number order
不存在 missing unknown exists none
批次 batch
分片 shard partition
统计 count sum stats
数量 count len total
比较 compare diff equal match
检查 check verify validate assert
校验 check verify validate
引用 cite reference source
条号 match pattern compile regex
开头 match start head prefix
正则 re compile match pattern
提示词 prompt
模型 model llm
改写 rewrite
历史 history messages
截断 trim clip truncate limit
预算 budget limit
日志 log logger
告警 alert notify
定时 schedule cron
任务 job task
状态 state status
进度 progress state done
完成 done finish complete
分类 classify kind label category type
转人工 human fallback manual
兜底 fallback default template
模板 template
金额 amount price
停 stop kill cancel break
退出 exit quit stop kill signal
恢复 resume recover restore reload
续 resume renew continue extend
继续 resume continue next
中断 interrupt abort resume break
步 step stage next
第一个 first next index
最后 last tail end final
最近 last recent tail latest
回执 receipt ack
确认 confirm ack verify
调用 call calls invoke request
工具 tool call
参数 args params argument
一样 same equal duplicate
相同 same equal duplicate
重复 repeat same duplicate loop
循环 loop for while
打转 loop stuck repeat same
卡住 stuck hang block timeout
占用 hold lock acquire owner
凭证 token credential owner
令牌 token
签名 sign signature digest hmac
加密 encrypt cipher crypto
密钥 key secret
哈希 hash digest
指纹 hash digest fingerprint
随机 random jitter shuffle
抽样 sample random
连接 connect connection pool dial
断线 disconnect reconnect close
重连 reconnect retry connect
心跳 heartbeat ping alive
订阅 subscribe topic consume
发送 send post emit publish
推送 push notify send publish
接收 receive recv consume read
消费 consume consumer poll ack
幂等 idempotent key duplicate exists
上传 upload put part
下载 download fetch get
导出 export write dump
导入 import load read
压缩 compress zip gzip
内存 memory buffer heap
缓冲 buffer flush
进程 process proc fork kill
线程 thread pool worker
协程 async await goroutine coroutine
信号 signal notify
启动 start init boot launch
关闭 close shutdown stop
初始 init setup default
默认 default fallback
上限 max limit cap
下限 min floor
最多 max limit
最少 min
平均 mean average avg
窗口 window slide
滑动 slide window
步长 step stride
概率 prob probability softmax
相似 similar cosine distance score
向量 vector embed embedding
索引 index
召回 recall retrieve search
训练 train fit epoch loss
损失 loss
特征 feature
标签 label tag target
标注 label annotate tag
评测 eval evaluate score metric
准确 accuracy precision correct
坐标 point position coord
角度 angle rotate degree
时间 time date now timestamp
日期 date day time
时区 timezone tz utc
金币 coin balance
余额 balance amount
扣 deduct decrease balance sub
折扣 discount rate price
价格 price amount cost
用户 user account
页面 page view render
渲染 render draw
点击 click event handler
输入 input value form
选择 select choose pick
过滤 filter exclude skip
跳过 skip continue ignore
忽略 ignore skip
拦 guard check reject block
拒绝 reject deny refuse
替换 replace substitute sub
敏感 mask redact sensitive
脱敏 mask redact anonymize
空 empty none null blank
"""
_PAIRS = tuple((line.split()[0], tuple(line.split()[1:])) for line in _WORDS.strip().splitlines())
_PART = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+")


def spoken(*parts) -> set[str]:
    """他这句话在代码里可能对应的词。"""
    text = " ".join(p or "" for p in parts)
    found = {word for name, words in _PAIRS if name in text for word in words}
    return found | {w.lower() for w in _PART.findall(text) if len(w) > 1}


def written(text: str) -> set[str]:
    """把标识符拆成单词。HeaderChanged和header_changed算同一种写法。"""
    words = {w.lower() for w in _PART.findall(text)}
    return words | {w[:-1] for w in words if len(w) > 3 and w.endswith("s")}


def ranked(refs, query):
    """按对得上的词从高到低排，返回(片段, 分数)。少见的词分量更重，一个都对不上的不列。"""
    wanted = spoken(*query)
    seen = [written(f"{ref.path}\n{ref.excerpt}") & wanted for ref in refs]
    scores = [sum(1 / sum(word in other for other in seen) for word in words) for words in seen]
    return sorted(((ref, score) for ref, score in zip(refs, scores, strict=True) if score), key=lambda pair: -pair[1])


def best(refs, query):
    """最相关的一段。都对不上时返回None，由调用方按原来的办法选。"""
    rows = ranked(refs, query)
    return rows[0][0] if rows else None


def runner_up(refs, query, chosen):
    """拿不准是哪一段时的第二候选：都对不上，或者第二名紧跟着第一名。拿得准就不多给。"""
    rows = ranked(refs, query)
    rest = [(ref, score) for ref, score in rows if ref != chosen]
    if not rows:
        return next((ref for ref in refs if ref != chosen), None)
    return rest[0][0] if rest and rest[0][1] >= rows[0][1] * 0.6 else None
