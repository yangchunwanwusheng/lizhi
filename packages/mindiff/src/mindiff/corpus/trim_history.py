# Keeps the system message and as many recent turns as the budget allows.
def trim_history(messages: list, counter, budget: int = 4000) -> list:
    """保留系统消息，再从最近的往前留，直到预算用完。"""
    system, turns = messages[0], messages[1:]
    left = budget - counter.count(system)
    kept = []
    for message in reversed(turns):
        cost = counter.count(message)
        if cost > left:
            break
        kept.append(message)
        left -= cost
    kept.append(system)
    return kept[::-1]
