# Turns text such as "1,200.50" into cents.
def parse_amount(text: str) -> int:
    """把金额文字换成分，负数和空值都拒绝。"""
    cleaned = text.strip().replace(",", "")
    if not cleaned:
        raise ValueError("empty amount")
    yuan, _, cents = cleaned.partition(".")
    total = int(yuan) * 100 + int((cents + "00")[:2])
    if total < 0:
        raise ValueError("negative amount")
    return total
