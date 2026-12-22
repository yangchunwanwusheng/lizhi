# Emails everyone and records the ones that failed.
def notify_all(users: list, mailer, log) -> dict:
    """一个人发送失败不影响其他人，最后汇总。"""
    sent, failed = 0, []
    for user in users:
        if not user.get("email"):
            continue
        try:
            mailer.send(user["email"], "weekly")
        except ConnectionError as error:
            log.warning(str(error))
            failed.append(user["id"])
            continue
        sent += 1
    return {"sent": sent, "failed": failed}
