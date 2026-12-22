# Averages each point with the ones just before it.
def smooth(values: list, window: int = 3) -> list:
    """每个点取自己和前面几个的平均，开头不足窗口就按实际个数算。"""
    if window < 1:
        raise ValueError("window must be at least 1")
    out = []
    for index in range(len(values)):
        part = values[max(0, index - window + 1) : index + 1]
        out.append(sum(part) / len(part))
    return out
