# dev-004 合成源码片段（三个文件合并在一份 fixture 中展示）
# 固定 commit：无；不代表真实仓库。

# --- orders.py ---
def create_order(items):
    return reserve_stock(items)


# --- stock.py ---
def reserve_stock(items):
    for item in items:
        item.reserved = True
    return items


# --- ledger.py ---
def write_ledger(items):
    # 静态可见：定义存在，但调用图中没有任何边指向它
    return [{"sku": item.sku} for item in items]
