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


def best(refs, query):
    """按对得上的词挑最相关的片段。少见的词分量更重。一个都对不上时返回None，由调用方按原来的办法选。"""
    wanted = spoken(*query)
    seen = [written(f"{ref.path}\n{ref.excerpt}") & wanted for ref in refs]
    if not any(seen):
        return None
    scores = [sum(1 / sum(word in other for other in seen) for word in words) for words in seen]
    return refs[scores.index(max(scores))]
