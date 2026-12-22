# Reserves every item of an order, or none of them.
def reserve_stock(items: list, warehouse) -> bool:
    """有一件不够，就把前面预留的都放回去。"""
    reserved = []
    for item in items:
        if not warehouse.reserve(item["sku"], item["count"]):
            for done in reserved:
                warehouse.release(done["sku"], done["count"])
            return False
        reserved.append(item)
    return True
