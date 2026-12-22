# Runs a scheduled job on one machine only.
async def run_once(job_id: str, lock, job, ttl: int = 60) -> bool:
    """抢到锁才执行，不管成败都释放锁。"""
    token = await lock.acquire(job_id, ttl=ttl)
    if not token:
        return False
    try:
        await job.run()
    finally:
        await lock.release(job_id, token)
    return True
