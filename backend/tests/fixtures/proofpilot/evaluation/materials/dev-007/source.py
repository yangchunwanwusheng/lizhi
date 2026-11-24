# dev-007 合成源码（可定位正例）
# 非真实仓库代码；固定 commit 为 none，以文件 sha256 固定内容。
def total_by_sku(orders):
    totals = {}
    for order in orders:
        if order["amount"] < 0:
            continue
        sku = order["sku"]
        totals[sku] = totals.get(sku, 0) + order["amount"]
    return totals
