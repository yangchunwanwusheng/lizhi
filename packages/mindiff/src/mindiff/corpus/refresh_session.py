# Extends a session only when it is about to expire.
def refresh_session(token: str, store, clock, margin: int = 300):
    """过期的拒绝，快过期的续期，其余原样返回。"""
    session = store.get(token)
    if session is None:
        raise PermissionError("unknown session")
    left = session["expires"] - clock.now()
    if left <= 0:
        store.delete(token)
        raise PermissionError("session expired")
    if left < margin:
        session["expires"] = clock.now() + 3600
        store.save(token, session)
    return session
