# Layers user settings over defaults, one level at a time.
def merge_config(defaults: dict, overrides: dict) -> dict:
    """逐层覆盖，值为None表示删掉这一项。"""
    merged = dict(defaults)
    for key, value in overrides.items():
        if value is None:
            merged.pop(key, None)
        elif isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = merge_config(merged[key], value)
        else:
            merged[key] = value
    return merged
