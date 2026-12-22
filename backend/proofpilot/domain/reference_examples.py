"""砺知原创教学实现，供阅读和对照。"""


def available_tools(scopes, tools):
    """根据当前授权范围筛选候选工具。"""
    return [tool.name for tool in tools if set(tool.permissions) <= scopes]


def review_citations(visible, read, cited):
    """所引片段必须已读且在授权范围内。"""
    return bool(cited) and set(cited) <= set(read) <= set(visible)


def select_fragment(fragments, key):
    """原始编号按不透明字符串处理。"""
    if not isinstance(key, str) or key not in fragments:
        return None
    return fragments[key]


def current_memory(entries, owner, project, consent):
    """先过滤授权，再决定本轮需要哪些材料。"""
    return [row for row in entries if row.owner == owner and row.project == project
            and row.consent == consent and row.active]


def pending_delivery(order, db):
    """保存订单和登记待发消息共用一个提交点。"""
    with db.transaction():
        db.insert_order(order)
        db.enqueue_outbox(order.id)
