# Moves money between two accounts inside one transaction.
def transfer(source: str, target: str, amount: int, ledger) -> bool:
    """余额不足返回False，任何一步出错都回滚。"""
    if amount <= 0:
        raise ValueError("amount must be positive")
    if ledger.balance(source) < amount:
        return False
    ledger.begin()
    try:
        ledger.debit(source, amount)
        ledger.credit(target, amount)
    except Exception:
        ledger.rollback()
        raise
    ledger.commit()
    return True
