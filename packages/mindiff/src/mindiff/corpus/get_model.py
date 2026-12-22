# Loads a model on first use and keeps only a few in memory.
def get_model(name: str, loaded: dict, loader, capacity: int = 2):
    """已加载的直接用，超过容量先卸掉最早加载的。"""
    if name in loaded:
        return loaded[name]
    if len(loaded) >= capacity:
        oldest = next(iter(loaded))
        loader.unload(loaded.pop(oldest))
    model = loader.load(name)
    loaded[name] = model
    return model
