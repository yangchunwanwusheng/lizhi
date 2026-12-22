# Decides whether a user may edit a document.
def can_edit(user, document, membership) -> bool:
    """归档的谁都不能改，本人能改，编辑以上的同组成员也能改。"""
    if document.archived:
        return False
    if user.id == document.owner_id:
        return True
    role = membership.role_of(user.id, document.team_id)
    return role in ("editor", "admin") and not document.locked
