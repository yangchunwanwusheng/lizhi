"""一场结束之后学怎么面这个人：教练提、排练试、考官盲判，结论由业务后端按规则下。"""

import os

os.environ.setdefault("TQDM_DISABLE", "1")  # Trainer会往终端画进度条。要赶在它被加载之前关掉
