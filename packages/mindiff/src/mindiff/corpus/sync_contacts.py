# Brings a local address book in line with the remote one.
def sync_contacts(remote: list, local: dict, store) -> dict:
    """新的添加，变了的更新，远端没有的删除。"""
    added, changed = 0, 0
    seen = set()
    for contact in remote:
        key = contact["id"]
        seen.add(key)
        if key not in local:
            store.add(contact)
            added += 1
        elif local[key] != contact["version"]:
            store.update(contact)
            changed += 1
    removed = [key for key in local if key not in seen]
    for key in removed:
        store.remove(key)
    return {"added": added, "changed": changed, "removed": len(removed)}
