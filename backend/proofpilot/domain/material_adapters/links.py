"""简历常把仓库地址做成超链接，正文里只剩“GitHub”几个字。只留代码托管平台上的仓库地址，别的链接一概不收。"""

import re

_MOST = 8
_REPOSITORY = re.compile(r"https?://(?:www\.)?(?:github|gitee|gitcode|atomgit)\.com/[\w.-]+/[\w.-]+", re.ASCII | re.IGNORECASE)


def repositories(targets) -> list[str]:
    """按出现的先后去重。带账号或令牌的地址对不上开头，自然留不下来。"""
    found = [hit[0] for target in targets if isinstance(target, str) and (hit := _REPOSITORY.match(target.strip()))]
    return list(dict.fromkeys(found))[:_MOST]
