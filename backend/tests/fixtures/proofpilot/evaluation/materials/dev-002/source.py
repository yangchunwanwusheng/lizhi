# dev-002 项目 A：acquire 有实现但不可重入
# 合成样例，非真实仓库代码；固定 commit 为 none。
class Lock:
    def acquire(self, timeout=1.0):
        return self.client.set(self.key, "1", nx=True, ex=timeout)


# dev-002 项目 B：同名类、同名方法，仅有占位
class Lock:
    def acquire(self, timeout=1.0):
        raise NotImplementedError
