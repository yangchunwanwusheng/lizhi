"""固定训练与复测题；可公开内容按题型选择，评分与提示由服务端独立保存。"""

from copy import deepcopy

from proofpilot.domain.agent_challenges import AGENT_E03_TASKS
from proofpilot.domain.agent_content import AGENT_E07_TASKS
from proofpilot.domain.engineering_challenges import ENGINEERING_RETESTS, FAMILY

RETEST_SCOPE_NOTE = "本任务复测统计仅检查任务内已记录的作答和提示；系统未核验其他任务或任务外的题目曝光，也未记录仅浏览未作答的情况，不能证明题目对你是全新或结果相互独立。"

LEGACY_TASK_IDS: tuple[str, ...] = (
    "python-boundary",
    "python-retest",
    "sql-join",
    "sql-retest",
    "java-idempotency",
    "java-retest",
    "python-retest-2",
    "python-retest-3",
    "python-retest-4",
    "python-retest-5",
    "sql-retest-2",
    "sql-retest-3",
    "sql-retest-4",
    "sql-retest-5",
    "java-retest-2",
    "java-retest-3",
    "java-retest-4",
    "java-retest-5",
)

TASKS = {
    "python-boundary": {
        "title": "Python · 修复空列表边界",
        "skill": "Python 边界条件",
        "phase": "training",
        "kind": "python",
        "prompt": "实现 maximum(xs)：返回整数列表最大值；空列表返回 None。请覆盖全负数、单元素和重复值。不要使用输入输出函数。",
        "hint": "初始值应来自实际数据，空输入单独处理。",
        "explanation": "固定 0 或 -1 会在全负数时出错；空列表没有最大元素。",
        "function": "maximum",
        "starter": "def maximum(xs):\n    best = 0\n    for x in xs:\n        best = max(best, x)\n    return best\n",
        "tests": [
            {"name": "空列表", "input": [[]], "expected": None},
            {"name": "全负数", "input": [[-9, -2, -7]], "expected": -2},
            {"name": "单元素", "input": [[4]], "expected": 4},
            {"name": "重复最大值", "input": [[3, 7, 7, 1]], "expected": 7},
        ],
    },
    "python-retest": {
        "title": "Python · 排查最短字符串",
        "skill": "Python 边界条件",
        "phase": "retest",
        "kind": "python",
        "prompt": "实现 shortest(xs)：返回最短字符串，同长度返回首次出现的元素；空列表返回 None。列表内的空字符串是合法值。",
        "explanation": "空字符串是合法元素；需区分空集合与集合中的空元素。",
        "function": "shortest",
        "starter": "def shortest(xs):\n    # 写下你的独立解法\n    pass\n",
        "tests": [
            {"name": "空集合", "input": [[]], "expected": None},
            {"name": "空字符串元素", "input": [["abc", "", "de"]], "expected": ""},
            {"name": "同长度顺序", "input": [["ab", "cd", "efg"]], "expected": "ab"},
            {"name": "普通输入", "input": [["hello", "xy", "abcd"]], "expected": "xy"},
        ],
    },
    "sql-join": {
        "title": "SQL · 保留没有订单的用户",
        "skill": "SQL 连接语义",
        "phase": "training",
        "kind": "sql",
        "prompt": "表 users(id INTEGER,name TEXT)、orders(id INTEGER,user_id INTEGER,status TEXT)。查询所有用户的 id "
        "与已支付（status='paid'）订单数，包括 0 单用户；按用户 id 升序。使用 SQLite 兼容 SQL。",
        "hint": "WHERE 会在连接后排除 NULL 扩展行；COUNT(*) 会计入它。",
        "explanation": "连接时过滤订单，COUNT 非空订单主键才能让无匹配者显示 0。",
        "starter": "SELECT u.id, COUNT(*)\n"
        "FROM users u LEFT JOIN orders o ON u.id=o.user_id\n"
        "WHERE o.status='paid'\n"
        "GROUP BY u.id ORDER BY u.id;",
        "tests": [
            {
                "name": "保留零订单用户",
                "input": "CREATE TABLE users(id INTEGER,name TEXT); CREATE TABLE orders(id INTEGER,user_id "
                "INTEGER,status TEXT); INSERT INTO users VALUES(1,'A'),(2,'B'),(3,'C'); INSERT INTO "
                "orders VALUES(1,1,'paid'),(2,1,'pending'),(3,3,'paid'),(4,3,'paid');",
                "expected": [[1, 1], [2, 0], [3, 2]],
            },
            {
                "name": "全部未支付",
                "input": "CREATE TABLE users(id INTEGER,name TEXT); CREATE TABLE orders(id INTEGER,user_id "
                "INTEGER,status TEXT); INSERT INTO users VALUES(7,'G'); INSERT INTO orders "
                "VALUES(1,7,'pending');",
                "expected": [[7, 0]],
            },
        ],
    },
    "sql-retest": {
        "title": "SQL · 统计没有借阅的图书",
        "skill": "SQL 连接语义",
        "phase": "retest",
        "kind": "sql",
        "prompt": "表 books(id INTEGER,title TEXT)、loans(id INTEGER,book_id INTEGER,returned INTEGER)。查询每本书 id "
        "和未归还（returned=0）借阅数，包括零借阅的书；按 id 升序。使用 SQLite 兼容 SQL。",
        "explanation": "保留左表与计数右表非空主键是两个独立要求。",
        "starter": "SELECT ...;",
        "tests": [
            {
                "name": "无借阅和已归还",
                "input": "CREATE TABLE books(id INTEGER,title TEXT); CREATE TABLE loans(id INTEGER,book_id "
                "INTEGER,returned INTEGER); INSERT INTO books VALUES(2,'A'),(3,'B'),(4,'C'); "
                "INSERT INTO loans VALUES(1,2,0),(2,2,1),(3,3,1);",
                "expected": [[2, 1], [3, 0], [4, 0]],
            }
        ],
    },
    "java-idempotency": {
        "title": "Java · 重复消费诊断",
        "skill": "消息幂等",
        "phase": "training",
        "kind": "choice",
        "prompt": (
            "订单消费者先查 Redis 标记，再扣库存，最后写标记。两个消费者同时收到同一业务事件，均未查到标记。哪种方案提供可核对的幂等约束？"
        ),
        "options": ["将重试间隔改为 10 秒", "只在内存加 synchronized", "业务事件唯一键与库存更新放入同一个数据库事务，冲突时不重复扣减"],
        "answer": 2,
        "hint": "需要覆盖并发、跨进程以及崩溃窗口。",
        "explanation": "先查后写存在竞态；唯一约束与同事务业务更新提供原子性。",
    },
    "java-retest": {
        "title": "Java · 支付回调重复入账",
        "skill": "消息幂等",
        "phase": "retest",
        "kind": "choice",
        "prompt": "支付渠道重复回调且本地可能在提交后、响应前崩溃。如何避免重复增加余额？",
        "options": [
            "渠道交易号建唯一约束，交易记录与余额变更同事务，重复请求读取已有结果",
            "每次请求生成一个新的 UUID 作为幂等键",
            "成功响应后才保存交易号",
        ],
        "answer": 0,
        "explanation": "同一业务必须使用稳定幂等键，且业务变更与去重事实原子提交。",
    },
    # 每族 5 道独立复测题：ALPHA=0.10 的双侧区间需要约 5 条干净观测才能越过阈值带，
    # 少于 5 道时 attained/not_attained 结构性不可达（identifiability 判定常量的取值条件）。
    "python-retest-2": {
        "title": "Python · 第二小的值",
        "skill": "Python 边界条件",
        "phase": "retest",
        "kind": "python",
        "prompt": "实现 second_smallest(xs)：返回整数列表中去重后第二小的值；不同值不足两个时返回 None。"
        "请覆盖重复值与全相等的情况。不要使用输入输出函数。",
        "explanation": "先去重再排序；不同值不足两个是空结果而非取第二个元素。",
        "function": "second_smallest",
        "starter": "def second_smallest(xs):\n    # 写下你的独立解法\n    pass\n",
        "tests": [
            {"name": "空列表", "input": [[]], "expected": None},
            {"name": "全相等", "input": [[5, 5, 5]], "expected": None},
            {"name": "两个不同值", "input": [[3, 7]], "expected": 7},
            {"name": "重复干扰", "input": [[4, 1, 3, 1]], "expected": 3},
            {"name": "全负数", "input": [[-9, -2, -7]], "expected": -7},
        ],
    },
    "python-retest-3": {
        "title": "Python · 前缀和列表",
        "skill": "Python 边界条件",
        "phase": "retest",
        "kind": "python",
        "prompt": "实现 prefix_totals(xs)：返回整数列表的前缀和列表，第 i 项等于前 i 项之和；空列表返回空列表。"
        "请覆盖负数与单元素。不要使用输入输出函数。",
        "explanation": "累加器从 0 起步，逐项累加后追加；结果与输入等长，不能漏掉最后一项。",
        "function": "prefix_totals",
        "starter": "def prefix_totals(xs):\n    # 写下你的独立解法\n    pass\n",
        "tests": [
            {"name": "空列表", "input": [[]], "expected": []},
            {"name": "单元素", "input": [[5]], "expected": [5]},
            {"name": "普通输入", "input": [[1, 2, 3]], "expected": [1, 3, 6]},
            {"name": "正负交替", "input": [[-1, 1, -1]], "expected": [-1, 0, -1]},
        ],
    },
    "python-retest-4": {
        "title": "Python · 安全平均值",
        "skill": "Python 边界条件",
        "phase": "retest",
        "kind": "python",
        "prompt": "实现 safe_average(xs)：返回整数列表的平均值（float）；空列表返回 None。"
        "请覆盖整除与非整除两种情况。不要使用输入输出函数。",
        "explanation": "空列表没有平均值，必须返回 None 而不是 0 之类的占位数。",
        "function": "safe_average",
        "starter": "def safe_average(xs):\n    # 写下你的独立解法\n    pass\n",
        "tests": [
            {"name": "空列表", "input": [[]], "expected": None},
            {"name": "单元素", "input": [[4]], "expected": 4.0},
            {"name": "非整除", "input": [[1, 2]], "expected": 1.5},
            {"name": "全负数", "input": [[-3, -3]], "expected": -3.0},
        ],
    },
    "python-retest-5": {
        "title": "Python · 统计负数个数",
        "skill": "Python 边界条件",
        "phase": "retest",
        "kind": "python",
        "prompt": "实现 count_negatives(xs)：返回整数列表中严格小于 0 的元素个数；空列表返回 0。注意 0 不是负数。不要使用输入输出函数。",
        "explanation": "严格小于与小于等于是两个判据；初始化计数为 0 并覆盖空列表。",
        "function": "count_negatives",
        "starter": "def count_negatives(xs):\n    # 写下你的独立解法\n    pass\n",
        "tests": [
            {"name": "空列表", "input": [[]], "expected": 0},
            {"name": "含零", "input": [[1, 0, -2, -3]], "expected": 2},
            {"name": "全零", "input": [[0, 0]], "expected": 0},
            {"name": "全负数", "input": [[-1, -5]], "expected": 2},
        ],
    },
    "sql-retest-2": {
        "title": "SQL · 统计空部门人数",
        "skill": "SQL 连接语义",
        "phase": "retest",
        "kind": "sql",
        "prompt": "表 departments(id INTEGER,name TEXT)、employees(id INTEGER,dept_id INTEGER)。"
        "查询每个部门的 id 与员工数，包括没有员工的部门；按部门 id 升序。使用 SQLite 兼容 SQL。",
        "explanation": "没有员工的部门经过 LEFT JOIN 仍保留一行；COUNT 非空主键才能计成 0。",
        "starter": "SELECT ...;",
        "tests": [
            {
                "name": "保留空部门",
                "input": "CREATE TABLE departments(id INTEGER,name TEXT); CREATE TABLE employees(id INTEGER,dept_id "
                "INTEGER); INSERT INTO departments VALUES(1,'研发'),(2,'法务'),(3,'市场'); INSERT INTO "
                "employees VALUES(1,1),(2,1),(3,3);",
                "expected": [[1, 2], [2, 0], [3, 1]],
            },
            {
                "name": "全部为空部门",
                "input": "CREATE TABLE departments(id INTEGER,name TEXT); CREATE TABLE employees(id INTEGER,dept_id "
                "INTEGER); INSERT INTO departments VALUES(7,'支持');",
                "expected": [[7, 0]],
            },
        ],
    },
    "sql-retest-3": {
        "title": "SQL · 统计商品订单明细",
        "skill": "SQL 连接语义",
        "phase": "retest",
        "kind": "sql",
        "prompt": "表 products(id INTEGER,name TEXT)、order_items(id INTEGER,product_id INTEGER,quantity INTEGER)。"
        "查询每个商品的 id 与订单明细条数，包括没有任何明细的商品；按商品 id 升序。使用 SQLite 兼容 SQL。",
        "explanation": "内连接会把从未售出的商品整行丢掉；计数列要用右表主键。",
        "starter": "SELECT ...;",
        "tests": [
            {
                "name": "保留无明细商品",
                "input": "CREATE TABLE products(id INTEGER,name TEXT); CREATE TABLE order_items(id INTEGER,product_id "
                "INTEGER,quantity INTEGER); INSERT INTO products VALUES(1,'键盘'),(2,'鼠标'),(3,'显示器'); "
                "INSERT INTO order_items VALUES(1,1,2),(2,1,1),(3,3,1);",
                "expected": [[1, 2], [2, 0], [3, 1]],
            },
            {
                "name": "全部无明细",
                "input": "CREATE TABLE products(id INTEGER,name TEXT); CREATE TABLE order_items(id INTEGER,product_id "
                "INTEGER,quantity INTEGER); INSERT INTO products VALUES(5,'耳机');",
                "expected": [[5, 0]],
            },
        ],
    },
    "sql-retest-4": {
        "title": "SQL · 统计已批改作业",
        "skill": "SQL 连接语义",
        "phase": "retest",
        "kind": "sql",
        "prompt": "表 students(id INTEGER,name TEXT)、submissions(id INTEGER,student_id INTEGER,graded INTEGER)。"
        "查询每个学生的 id 与已批改（graded=1）作业数，包括没有任何作业的学生；按学生 id 升序。使用 SQLite 兼容 SQL。",
        "explanation": "连接条件里过滤 graded，同时用 COUNT 非空主键，两个要求缺一不可。",
        "starter": "SELECT ...;",
        "tests": [
            {
                "name": "保留无作业学生",
                "input": "CREATE TABLE students(id INTEGER,name TEXT); CREATE TABLE submissions(id INTEGER,student_id "
                "INTEGER,graded INTEGER); INSERT INTO students VALUES(1,'甲'),(2,'乙'),(3,'丙'); INSERT "
                "INTO submissions VALUES(1,1,1),(2,1,0),(3,3,1);",
                "expected": [[1, 1], [2, 0], [3, 1]],
            },
            {
                "name": "全部未批改",
                "input": "CREATE TABLE students(id INTEGER,name TEXT); CREATE TABLE submissions(id INTEGER,student_id "
                "INTEGER,graded INTEGER); INSERT INTO students VALUES(9,'丁'); INSERT INTO submissions "
                "VALUES(1,9,0);",
                "expected": [[9, 0]],
            },
        ],
    },
    "sql-retest-5": {
        "title": "SQL · 统计会员消费笔数",
        "skill": "SQL 连接语义",
        "phase": "retest",
        "kind": "sql",
        "prompt": "表 members(id INTEGER,nickname TEXT)、purchases(id INTEGER,member_id INTEGER,paid INTEGER)。"
        "查询每个会员的 id 与已支付（paid=1）消费笔数，包括 0 笔的会员；按会员 id 升序。使用 SQLite 兼容 SQL。",
        "explanation": "WHERE 会把零消费会员过滤掉；计数未支付的行也要被排除。",
        "starter": "SELECT ...;",
        "tests": [
            {
                "name": "保留零消费会员",
                "input": "CREATE TABLE members(id INTEGER,nickname TEXT); CREATE TABLE purchases(id INTEGER,member_id "
                "INTEGER,paid INTEGER); INSERT INTO members VALUES(1,'A'),(2,'B'),(3,'C'); INSERT INTO "
                "purchases VALUES(1,1,1),(2,2,0),(3,3,1),(4,3,0);",
                "expected": [[1, 1], [2, 0], [3, 1]],
            },
            {
                "name": "只有未支付",
                "input": "CREATE TABLE members(id INTEGER,nickname TEXT); CREATE TABLE purchases(id INTEGER,member_id "
                "INTEGER,paid INTEGER); INSERT INTO members VALUES(4,'D'); INSERT INTO purchases "
                "VALUES(1,4,0);",
                "expected": [[4, 0]],
            },
        ],
    },
    "java-retest-2": {
        "title": "Java · 重试请求的幂等键",
        "skill": "消息幂等",
        "phase": "retest",
        "kind": "choice",
        "prompt": "下单接口因网络超时被客户端重试。服务端应把什么作为幂等键来拒绝重复创建订单？",
        "options": [
            "每次请求到达时生成新的时间戳作为键",
            "客户端在多次重试间保持不变的业务请求号（如订单请求 ID）",
            "数据库自增主键，插入后再查重",
            "按来源 IP 限流即可，不需要幂等键",
        ],
        "answer": 1,
        "explanation": "幂等键必须在重试间保持稳定并由业务语义保证唯一；每次新生成的键无法识别重复。",
    },
    "sql-preserve-1": {
        "requires_issue": True,
        "title": "SQL · 展示所有工位的预约明细",
        "skill": "SQL 连接语义",
        "sql_skills": ["preserve_rows"],
        "phase": "retest",
        "kind": "sql",
        "prompt": "给定 desks(id INTEGER)、bookings(id INTEGER,desk_id INTEGER)。逐行列出工位 ID 与预约 ID。"
        "没有预约的工位也输出一行，预约 ID 留空；按工位 ID、预约 ID 升序。",
        "explanation": "从工位出发连接预约，保留没有预约的工位。",
        "starter": "SELECT ...;",
        "tests": [
            {
                "name": "无预约与多次预约",
                "input": "CREATE TABLE desks(id INTEGER); CREATE TABLE bookings(id INTEGER,desk_id INTEGER); "
                "INSERT INTO desks VALUES(3),(8),(9); INSERT INTO bookings VALUES(20,9),(11,8),(10,8);",
                "expected": [[3, None], [8, 10], [8, 11], [9, 20]],
            },
            {
                "name": "预约为空",
                "input": "CREATE TABLE desks(id INTEGER); CREATE TABLE bookings(id INTEGER,desk_id INTEGER); "
                "INSERT INTO desks VALUES(17),(12);",
                "expected": [[12, None], [17, None]],
            },
        ],
    },
    "sql-preserve-2": {
        "requires_issue": True,
        "title": "SQL · 列出每个团队的在岗成员",
        "skill": "SQL 连接语义",
        "sql_skills": ["preserve_rows"],
        "phase": "retest",
        "kind": "sql",
        "prompt": "给定 teams(id INTEGER)、members(id INTEGER,team_id INTEGER,active INTEGER)。"
        "列出每个团队的 ID 和在岗成员（active=1）的 ID，没有在岗成员时成员 ID 留空；按团队和成员 ID 升序。",
        "explanation": "在匹配成员时限定在岗状态，使所有团队都能出现在结果中。",
        "starter": "SELECT ...;",
        "tests": [
            {
                "name": "离岗与多人团队",
                "input": "CREATE TABLE teams(id INTEGER); CREATE TABLE members(id INTEGER,team_id INTEGER,active INTEGER); "
                "INSERT INTO teams VALUES(9),(2),(5); INSERT INTO members VALUES(10,2,0),(12,5,1),(11,5,1);",
                "expected": [[2, None], [5, 11], [5, 12], [9, None]],
            },
            {
                "name": "仅有离岗成员",
                "input": "CREATE TABLE teams(id INTEGER); CREATE TABLE members(id INTEGER,team_id INTEGER,active INTEGER); "
                "INSERT INTO teams VALUES(6); INSERT INTO members VALUES(34,6,0);",
                "expected": [[6, None]],
            },
        ],
    },
    "sql-count-1": {
        "requires_issue": True,
        "title": "SQL · 汇总各批次有效样品数",
        "skill": "SQL 连接语义",
        "sql_skills": ["count_matches"],
        "phase": "retest",
        "kind": "sql",
        "prompt": "给定已整理的 batch_rows(batch_id INTEGER,sample_id INTEGER)，每行表示一个样品或空占位。"
        "输出每个批次 ID 和样品 ID 非空的行数，按批次 ID 升序。",
        "explanation": "对给定明细按批次分组，计数时只计非空样品。",
        "starter": "SELECT ...;",
        "tests": [
            {
                "name": "空占位与多件样品",
                "input": "CREATE TABLE batch_rows(batch_id INTEGER,sample_id INTEGER); "
                "INSERT INTO batch_rows VALUES(4,NULL),(7,90),(7,92),(11,NULL),(11,120);",
                "expected": [[4, 0], [7, 2], [11, 1]],
            },
            {
                "name": "不同批次",
                "input": "CREATE TABLE batch_rows(batch_id INTEGER,sample_id INTEGER); INSERT INTO batch_rows VALUES(1,14),(8,NULL);",
                "expected": [[1, 1], [8, 0]],
            },
        ],
    },
    "sql-count-2": {
        "requires_issue": True,
        "title": "SQL · 统计各站点已回传的读数",
        "skill": "SQL 连接语义",
        "sql_skills": ["count_matches"],
        "phase": "retest",
        "kind": "sql",
        "prompt": "给定 readings(station_id INTEGER,value INTEGER)，每行记录一次采样。NULL 表示没有回传，0 是有效读数。"
        "输出每个站点 ID 与已回传的读数条数，重复读数按条计算；按站点 ID 升序。",
        "explanation": "计数非空读数，同时保留数值为零和内容重复的采样。",
        "starter": "SELECT ...;",
        "tests": [
            {
                "name": "零读数与重复采样",
                "input": "CREATE TABLE readings(station_id INTEGER,value INTEGER); "
                "INSERT INTO readings VALUES(2,0),(2,0),(2,NULL),(5,NULL),(8,11);",
                "expected": [[2, 2], [5, 0], [8, 1]],
            },
            {
                "name": "负数与未回传",
                "input": "CREATE TABLE readings(station_id INTEGER,value INTEGER); INSERT INTO readings VALUES(12,-1),(4,NULL);",
                "expected": [[4, 0], [12, 1]],
            },
        ],
    },
    "sql-transfer-1": {
        "requires_issue": True,
        "title": "SQL · 汇总场馆实际到访人数",
        "skill": "SQL 连接语义",
        "phase": "retest",
        "kind": "sql",
        "prompt": "表 venues(id INTEGER)、visits(venue_id INTEGER,person_id INTEGER)。同一人可多次进场，"
        "person_id 为 NULL 的日志没有有效身份。输出所有场馆的 ID 与不同有效访客数（含 0 人场馆），按场馆 ID 升序。",
        "explanation": "保留所有场馆，并对非空身份去重计数。",
        "starter": "SELECT ...;",
        "tests": [
            {
                "name": "重复来访、空身份与空场馆",
                "input": "CREATE TABLE venues(id INTEGER); CREATE TABLE visits(venue_id INTEGER,person_id INTEGER); "
                "INSERT INTO venues VALUES(1),(4),(8); INSERT INTO visits VALUES(4,NULL),(8,6),(8,6),(8,7),(8,NULL);",
                "expected": [[1, 0], [4, 0], [8, 2]],
            },
            {
                "name": "跨场馆访客",
                "input": "CREATE TABLE venues(id INTEGER); CREATE TABLE visits(venue_id INTEGER,person_id INTEGER); "
                "INSERT INTO venues VALUES(10),(12),(17); INSERT INTO visits VALUES(10,3),(12,3);",
                "expected": [[10, 1], [12, 1], [17, 0]],
            },
        ],
    },
    "sql-transfer-2": {
        "requires_issue": True,
        "title": "SQL · 统计各时段已确认的到件",
        "skill": "SQL 连接语义",
        "phase": "retest",
        "kind": "sql",
        "prompt": "表 slots(id INTEGER,start_min INTEGER,end_min INTEGER)、arrivals(id INTEGER,minute INTEGER,confirmed INTEGER)。"
        "输出每个时段的 ID 和该时段内已确认（confirmed=1）的到件数。起始分钟计入、结束分钟不计入；"
        "无到件的时段也输出，按时段 ID 升序。",
        "explanation": "按半开时间区间与确认状态匹配到件，空时段仍要输出零。",
        "starter": "SELECT ...;",
        "tests": [
            {
                "name": "相邻时段边界与空时段",
                "input": "CREATE TABLE slots(id INTEGER,start_min INTEGER,end_min INTEGER); "
                "CREATE TABLE arrivals(id INTEGER,minute INTEGER,confirmed INTEGER); "
                "INSERT INTO slots VALUES(2,0,10),(4,10,20),(9,20,30); "
                "INSERT INTO arrivals VALUES(1,0,1),(2,10,1),(3,10,1),(4,21,0),(5,30,1);",
                "expected": [[2, 1], [4, 2], [9, 0]],
            },
            {
                "name": "空队列",
                "input": "CREATE TABLE slots(id INTEGER,start_min INTEGER,end_min INTEGER); "
                "CREATE TABLE arrivals(id INTEGER,minute INTEGER,confirmed INTEGER); INSERT INTO slots VALUES(6,8,12);",
                "expected": [[6, 0]],
            },
        ],
    },
    "java-retest-3": {
        "title": "Java · 去重表与库存扣减",
        "skill": "消息幂等",
        "phase": "retest",
        "kind": "choice",
        "prompt": "消费者处理消息需要同时写去重表和扣减库存。如何保证崩溃窗口内不出现重复扣减？",
        "options": [
            "先提交去重表，事务外再扣库存",
            "扣完库存再异步补写去重表",
            "去重插入与库存扣减放在同一个数据库事务，由唯一约束挡住并发重复",
            "用分布式锁锁住消费者即可，不需要去重表",
        ],
        "answer": 2,
        "explanation": "去重事实与业务变更必须原子提交；拆开任一侧都会留下重复窗口。",
    },
    "java-retest-4": {
        "title": "Java · 天然幂等的接口",
        "skill": "消息幂等",
        "phase": "retest",
        "kind": "choice",
        "prompt": "以下哪个接口设计是天然幂等的，重复调用不会产生额外副作用？",
        "options": [
            "POST /coupon/redeem 给账户加一张优惠券",
            "PUT /profile/email 将邮箱设置为请求中的固定值",
            "POST /sign 每次调用累加一次积分",
            "POST /sms 向用户发送一条验证码短信",
        ],
        "answer": 1,
        "explanation": "把状态设置为固定值重复执行结果不变；累加、发放、发送都会随调用次数产生新副作用。",
    },
    "java-retest-5": {
        "title": "Java · 去重记录的清理时机",
        "skill": "消息幂等",
        "phase": "retest",
        "kind": "choice",
        "prompt": "去重表需要按时间清理过期记录。哪种清理策略不会重新打开重复消费窗口？",
        "options": [
            "消息处理完立即删除对应去重记录",
            "把去重记录保留到业务重试窗口之外（超过上游最大重试时长）再删除",
            "定期清空整张去重表",
            "去重记录永不过期且不设上限",
        ],
        "answer": 1,
        "explanation": "上游仍可能重试的窗口内删除去重记录等于重开重复窗口；按最大重试时长保留才安全。",
    },
}


# 训练题与同族复测题解法同构；复测题由题库在提交时快照里显式声明独立复测，
# 独立性不由后端事后推断（!36 已否决）。旧 phase 仅供现有消费者兼容。
for task_id, task in TASKS.items():
    family = {
        "Python 边界条件": "sequence-initialization",
        "SQL 连接语义": "outer-join-count",
        "消息幂等": "transactional-deduplication",
    }[task["skill"]]
    is_retest = task["phase"] == "retest"
    task.update(
        family_id=family,
        split="retest" if is_retest else "train",
        difficulty="introductory",
        prerequisite=[],
        grade_version="proofpilot-challenges-v1",
        hint_level=0,
        hint_levels=[1] if "hint" in task else [],
        expected_minutes=8,
        independent_retest=is_retest,
    )
    if task["kind"] != "choice":
        task.pop("answer", None)
        task.pop("options", None)
    if task["kind"] == "sql":
        task.setdefault("sql_skills", ["preserve_rows", "count_matches"])
        task["grade_version"] = "proofpilot-sql-v2"

# 追加 Agent 应用岗位 E07 内容包与 E03 实操题族；保持既有 18 题与 E07 12 题字典及冻结摘要逐字节不变。
# 注意：CANDIDATE_TASKS（待 D06 执行器能力验收）绝不合入 TASKS 或对外发布。
for _agent_task_id, _agent_task in (*AGENT_E07_TASKS.items(), *AGENT_E03_TASKS.items()):
    TASKS[_agent_task_id] = deepcopy(_agent_task)


# Python工程处理使用独立题族，不与SQL记录分析混合测量。
TASKS["agent-python-idempotent-deliveries"] = {
    "title": "Python · 处理作业重复投递与冲突",
    "skill": "Python 作业处理与恢复",
    "skill_id": "permissions-recovery",
    "role_ids": ["agent-app-dev"],
    "family_id": FAMILY,
    "introduced_revision": "2026-11-24.1",
    "phase": "training",
    "split": "train",
    "kind": "python",
    "difficulty": "intermediate",
    "prerequisite": [],
    "grade_version": "proofpilot-agent-python-delivery-v1",
    "hint_level": 0,
    "hint_levels": [1],
    "expected_minutes": 10,
    "independent_retest": False,
    "function": "process_deliveries",
    "prompt": (
        "实现 process_deliveries(records)。records按到达顺序给出，每条是"
        "[任务ID, 请求ID, 内容指纹]。同一任务内某请求首次到达返回'accept'并产生一次副作用；"
        "之后指纹相同返回'replay'，不同返回'conflict'，均不产生副作用，也不能覆盖首次指纹。"
        "不同任务可使用相同请求ID。返回[结果列表, 副作用列表]，副作用按首次接收顺序记录"
        "[任务ID, 请求ID, 指纹]。空输入返回[[], []]。本题是内存中的顺序模拟，"
        "不证明真实数据库事务、并发原子性或崩溃恢复。只定义目标函数，不能导入或调用对象方法。"
    ),
    "hint": "用(任务ID, 请求ID)共同定位首次指纹；冲突不能改写它。",
    "explanation": "按任务与请求的组合键识别重放；冲突不修改已接收记录或产生副作用。",
    "starter": (
        "def process_deliveries(records):\n"
        "    results = []\n"
        "    effects = []\n"
        "    for task_id, request_id, fingerprint in records:\n"
        "        results = results + ['accept']\n"
        "        effects = effects + [[task_id, request_id, fingerprint]]\n"
        "    return [results, effects]\n"
    ),
    "tests": [
        {"name": "空投递", "input": [[]], "expected": [[], []]},
        {"name": "重放不产生第二次副作用", "input": [[[1, "r", "a"], [1, "r", "a"]]], "expected": [["accept", "replay"], [[1, "r", "a"]]]},
        {
            "name": "冲突不能覆盖首次指纹",
            "input": [[[1, "r", "a"], [1, "r", "b"], [1, "r", "a"], [1, "r", "b"]]],
            "expected": [["accept", "conflict", "replay", "conflict"], [[1, "r", "a"]]],
        },
        {
            "name": "跨任务相同请求独立处理",
            "input": [[[1, "r", "a"], [2, "r", "b"], [2, "r", "b"], [1, "s", "a"]]],
            "expected": [["accept", "accept", "replay", "accept"], [[1, "r", "a"], [2, "r", "b"], [1, "s", "a"]]],
        },
        {
            "name": "不同请求相同指纹各自处理",
            "input": [[[1, "x", "z"], [1, "y", "z"]]],
            "expected": [["accept", "accept"], [[1, "x", "z"], [1, "y", "z"]]],
        },
    ],
}

TASKS.update(deepcopy(ENGINEERING_RETESTS))


def hint_exposure(task: dict) -> str:
    """提示暴露范围：训练题可给一次提示，复测题一律不提供。

    这是服务端判定，``commands.hint`` 也按同一规则拒绝，前端隐藏不是边界。
    """
    return "training_only" if task["phase"] == "training" and "hint" in task else "none"


def feedback_exposure(task: dict) -> str:
    """作答反馈何时可见：训练题即时，复测题在任务结束后统一回顾。"""
    return "immediate" if task["phase"] == "training" else "after_mission"


def catalog(role_id: str | None = None, *, task_ids: set[str] | None = None) -> list[dict]:
    """白名单公开题面与契约；不公开答案、提示正文、评分 rubric、错误锚点或隐藏测试。"""
    public_fields = {
        "title",
        "skill",
        "skill_id",
        "role_ids",
        "phase",
        "kind",
        "prompt",
        "options",
        "starter",
        "family_id",
        "split",
        "difficulty",
        "prerequisite",
        "grade_version",
        "hint_level",
        "hint_levels",
        "expected_minutes",
        "independent_retest",
        "external_prior_exposure_policy",
    }
    entries = []
    for key, task in TASKS.items():
        task_roles = task.get("role_ids") or []
        if task_ids is not None and key not in task_ids:
            continue
        if task_ids is None and task_roles and role_id not in task_roles:
            continue
        fields = public_fields
        if task.get("requires_issue"):
            fields = (public_fields - {"prompt", "starter", "options"}) | {"requires_issue"}
        entry = {"id": key, **deepcopy({k: v for k, v in task.items() if k in fields})}        # 帮助暴露字段是派生契约：题库只声明 phase 与是否有 hint，暴露范围由服务端定。
        entry["hint_exposure"] = hint_exposure(task)
        entry["feedback_exposure"] = feedback_exposure(task)
        entries.append(entry)
    return entries


def grade(task_id: str, answer: int) -> dict:
    """仅为合法选择题作答评分；输入或系统故障不构造能力失败成绩。"""
    task = TASKS[task_id]
    if task["kind"] != "choice":
        raise ValueError("可执行题必须通过隔离执行器评分")
    if type(answer) is not int or not 0 <= answer < len(task["options"]):
        raise ValueError("无效的选项：答案必须是有效选项序号")

    passed = answer == task["answer"]
    return {
        "passed": passed,
        "feedback": task["explanation"],
        "skill": task["skill"],
        "phase": task["phase"],
        "minutes": task["expected_minutes"],
        "family_id": task["family_id"],
        "split": task["split"],
        "grade_version": task["grade_version"],
        "hint_level": task["hint_level"],
        "independent_retest": task["independent_retest"],
        "status": "correct" if passed else "incorrect",
        "error_type": None if passed else "answer_incorrect",
        "scope": "结构化诊断，不等于代码执行或工程能力认证",
    }
