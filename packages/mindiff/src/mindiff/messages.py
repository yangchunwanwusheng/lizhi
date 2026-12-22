"""误解与事实的说法。中文和英文各一份，键与占位符保持一致。"""

BELIEFS = {
    "boundary.closed": {
        "zh": ("{a} 恰好等于 {b} 时，不满足这个条件", "代码写的是 {op}，恰好相等时也算"),
        "en": ("when {a} equals {b} exactly, the condition is false", "the code says {op}, so exactly equal counts"),
    },
    "boundary.open": {
        "zh": ("{a} 恰好等于 {b} 时，也满足这个条件", "代码写的是 {op}，恰好相等时不算"),
        "en": ("when {a} equals {b} exactly, the condition still holds", "the code says {op}, so exactly equal does not count"),
    },
    "count.literal": {"zh": ("这里是 {new}", "代码里是 {old}"), "en": ("the number here is {new}", "the code says {old}")},
    "count.more": {
        "zh": ("总共会执行 {n} + 1 次（先试一次，再重试 {n} 次）", "总共只执行 {n} 次"),
        "en": ("it runs {n} + 1 times in total (one try, then {n} retries)", "it runs {n} times in total"),
    },
    "count.less": {"zh": ("总共执行 {n} - 1 次", "总共执行 {n} 次"), "en": ("it runs {n} - 1 times in total", "it runs {n} times in total")},
    "count.slice": {"zh": ("取到第 {n} 个为止，并且包含它", "切片不包含右端点"), "en": ("the slice includes index {n}", "a slice excludes its right end")},
    "logic.and": {"zh": ("满足其中一个条件就够", "几个条件必须同时满足"), "en": ("any one of the conditions is enough", "all of the conditions must hold")},
    "logic.or": {"zh": ("几个条件要同时满足", "满足其中一个条件就够"), "en": ("all of the conditions must hold", "any one of the conditions is enough")},
    "catch.wide": {
        "zh": ("任何异常都会走进这个分支", "只有 {kinds} 会被接住，其他异常直接抛出"),
        "en": ("any exception ends up in this branch", "only {kinds} is caught here; anything else propagates"),
    },
    "rethrow.swallowed": {"zh": ("异常到这里就被吞掉了", "处理之后会继续往外抛"), "en": ("the exception is swallowed here", "it is raised again after handling")},
    "rethrow.raised": {
        "zh": ("处理之后还会继续往外抛", "异常到这里就被接住，不再往外抛"),
        "en": ("the exception is raised again after handling", "the exception stops here and is not raised again"),
    },
    "rethrow.returned": {
        "zh": ("出错会直接抛给调用方", "异常被接住，改为返回结果"),
        "en": ("a failure is raised to the caller", "the exception is caught and a value is returned instead"),
    },
    "rethrow.continued": {
        "zh": ("出错会直接抛给调用方", "异常被接住，继续下一轮"),
        "en": ("a failure is raised to the caller", "the exception is caught and the loop moves on"),
    },
    "loop.stop": {"zh": ("遇到这种情况就整个停下", "只跳过这一个，后面的继续处理"), "en": ("the whole loop stops here", "only this item is skipped; the rest still run")},
    "loop.skip": {"zh": ("只跳过这一个，后面的继续处理", "遇到这种情况就整个停下"), "en": ("only this item is skipped; the rest still run", "the whole loop stops here")},
    "divide.keep": {"zh": ("结果会保留小数", "这里是整除，小数部分直接丢掉"), "en": ("the result keeps its decimals", "this is floor division; the fraction is dropped")},
    "divide.floor": {"zh": ("结果会取整", "这里保留小数"), "en": ("the result is rounded down", "the decimals are kept")},
    "sort.up": {"zh": ("从小到大排", "从大到小排"), "en": ("sorted ascending", "sorted descending")},
    "sort.down": {"zh": ("从大到小排", "从小到大排"), "en": ("sorted descending", "sorted ascending")},
    "sort.max": {"zh": ("取较大的那个", "取较小的那个"), "en": ("takes the larger one", "takes the smaller one")},
    "sort.min": {"zh": ("取较小的那个", "取较大的那个"), "en": ("takes the smaller one", "takes the larger one")},
    "missing.raises": {"zh": ("键不存在时会报错", "键不存在时得到 {default}，不会报错"), "en": ("a missing key raises an error", "a missing key gives {default}; nothing is raised")},
    "missing.none": {"zh": ("键不存在时得到None", "键不存在时直接抛KeyError"), "en": ("a missing key gives None", "a missing key raises KeyError")},
    "timeout.absent": {
        "zh": ("这里没有设置超时，会一直等", "设置了 timeout={value}，超时会抛异常"),
        "en": ("there is no timeout here, so it waits forever", "timeout={value} is set, so it raises when time runs out"),
    },
    "timeout.present": {
        "zh": ("对方一直不响应时，等一会儿就会超时报错", "这一行没有传timeout。如果客户端本身也没配置，就会一直等下去"),
        "en": ("if the other side never answers, this times out", "no timeout is passed on this line; unless the client sets one, it waits forever"),
    },
    "guard.raise": {"zh": ("没有想起这里还有一道检查：{cond}", "满足 {cond} 时会直接报错"), "en": ("there is no check for {cond}", "when {cond}, it raises")},
    "guard.return": {"zh": ("没有想起这里还有一道检查：{cond}", "满足 {cond} 时会提前返回"), "en": ("there is no check for {cond}", "when {cond}, it returns early")},
    "guard.continue": {"zh": ("没有想起这里还有一道检查：{cond}", "满足 {cond} 时会跳过这一个"), "en": ("there is no check for {cond}", "when {cond}, it skips this item")},
    "guard.break": {"zh": ("没有想起这里还有一道检查：{cond}", "满足 {cond} 时会停止循环"), "en": ("there is no check for {cond}", "when {cond}, it stops the loop")},
    "guard.extra": {"zh": ("没有想起 {cond} 时还会多做一步", "满足 {cond} 时会执行 {what}"), "en": ("nothing extra happens when {cond}", "when {cond}, it also runs {what}")},
    "negate": {"zh": ("条件正好相反：{flipped}", "代码的条件是 {cond}"), "en": ("the condition is the opposite: {flipped}", "the code checks {cond}")},
    "order": {"zh": ("先 {second}，再 {first}", "代码先 {first}，再 {second}"), "en": ("{second} happens before {first}", "the code runs {first} first, then {second}")},
    "drop": {"zh": ("没有想起这里还会执行 {what}", "这里会执行 {what}"), "en": ("{what} is not called here", "{what} is called here")},
    "empty.param": {"zh": ("{name} 为空时会直接返回 {value}", "代码没有先检查 {name} 是否为空"), "en": ("an empty {name} returns {value} right away", "the code never checks whether {name} is empty")},
    "empty.result": {
        "zh": ("{call} 查不到时会直接返回None", "代码没有检查 {name} 是否为空"),
        "en": ("if {call} finds nothing, it returns None", "the code never checks whether {name} is empty"),
    },
    "swallow": {"zh": ("{call} 失败时会被接住，返回None", "{call} 失败时异常会直接抛给调用方"), "en": ("if {call} fails, it is caught and None is returned", "if {call} fails, the exception reaches the caller")},
    "alias": {"zh": ("传入的 {name} 不会被改动", "函数会直接改动调用方传入的 {name}"), "en": ("the {name} you pass in is left untouched", "the function modifies the caller's {name} in place")},
    "shared": {"zh": ("不传 {name} 时，每次都从空的开始", "默认的 {name} 只创建一次，多次调用共用同一个"), "en": ("without {name}, every call starts empty", "the default {name} is created once and shared by all calls")},
    "repeat": {"zh": ("同样的请求再来一次会被拦住，不会重复执行", "代码没有识别重复请求，会再执行一遍"), "en": ("an identical second call is blocked", "nothing detects duplicates; it runs again")},
    "normalize": {"zh": ("{name} 的大小写和首尾空格会被忽略", "代码按原样比较，大小写和空格都算不同"), "en": ("case and surrounding spaces in {name} are ignored", "the comparison is exact; case and spaces matter")},
}

ERRORS = {
    "too_big": {"zh": "文件超过200KB，请选取其中一个模块。", "en": "The file is over 200 KB. Pick a single module."},
    "syntax": {"zh": "第{line}行有语法错误，先修好再来。", "en": "Syntax error on line {line}. Fix it first."},
    "unparsable": {"zh": "这段代码无法解析，请检查是否粘贴完整。", "en": "This code cannot be parsed. Check that it was pasted in full."},
    "not_found": {"zh": "没有在这份代码里找到 {entry}。", "en": "{entry} was not found in this code."},
    "too_slow": {"zh": "这个函数运行太久，没能在时限内完成探查。换一个更短的函数试试。", "en": "This function took too long to explore. Try a shorter one."},
    "crashed": {"zh": "这段代码没能在隔离环境里跑起来。换一个函数，或只保留相关部分再试。", "en": "This code could not run in isolation. Try another function, or keep only the relevant part."},
    "flat": {"zh": "这个函数没有分支、循环或外部调用，没有容易记错的地方。换一个更有逻辑的函数。", "en": "No branches, loops or outside calls here, so there is little to misremember. Try a function with more logic."},
    "no_split": {"zh": "没有找到能让不同理解分出高下的输入。换一个有分支或外部调用的函数。", "en": "No input separates the different readings. Try a function with branches or outside calls."},
    "no_scenario": {"zh": "没有找到可以运行的场景。", "en": "No runnable scenario was found."},
    "internal": {"zh": "第{line}行访问了解释器内部属性 {name}，为了安全不会执行。", "en": "Line {line} touches the interpreter internal {name}, so it will not be run."},
    "special": {"zh": "第{line}行使用了特殊名称 {name}，为了安全不会执行。", "en": "Line {line} uses the special name {name}, so it will not be run."},
    "dynamic": {"zh": "第{line}行使用了 {name}，不能安全执行。", "en": "Line {line} uses {name}, which cannot be run safely."},
    "no_class": {"zh": "没能载入这个类。", "en": "The class could not be loaded."},
    "bad_choice": {"zh": "这个选项不属于当前问题。", "en": "That option does not belong to this question."},
    "asked": {"zh": "这一题已经押过了。", "en": "That question has already been answered."},
    "rule_missing": {"zh": "规则缺少：{fields}", "en": "The rule is missing: {fields}"},
    "rule_long": {"zh": "规则太长。一条规则只描述一处容易记错的写法。", "en": "The rule is too long. One rule describes one easily misremembered spot."},
    "rule_syntax": {"zh": "规则不是合法的Python写法：{detail}", "en": "The rule is not valid Python: {detail}"},
    "rule_empty": {"zh": "pattern不能为空。", "en": "pattern cannot be empty."},
    "rule_any": {"zh": "pattern只有一个记号，会匹配任何代码。请写出具体的写法。", "en": "pattern is a single placeholder and matches everything. Write concrete code."},
    "rule_unbound": {"zh": "rewrite用到了pattern里没有的记号：{names}", "en": "rewrite uses placeholders that pattern does not have: {names}"},
    "rule_same": {"zh": "pattern和rewrite是同一种写法，没有描述任何误解。", "en": "pattern and rewrite are the same code, so no misconception is described."},
    "prop_empty": {"zh": "{label} 不能为空。没有前提时写 True。", "en": "{label} cannot be empty. Write True when there is no premise."},
    "prop_long": {"zh": "{label} 太长，请写成更直接的条件。", "en": "{label} is too long. Write a more direct condition."},
    "prop_syntax": {"zh": "{label} 不是合法的Python表达式：{text}", "en": "{label} is not a valid Python expression: {text}"},
    "prop_node": {"zh": "{label} 里不能使用 {name}。", "en": "{name} is not allowed in {label}."},
    "prop_name": {"zh": "{label} 用了不认识的名字 {name}。", "en": "{label} uses an unknown name: {name}."},
    "prop_read": {"zh": "不能读取 .{name}", "en": "cannot read .{name}"},
    "prop_eval": {"zh": "求值失败：{detail}", "en": "evaluation failed: {detail}"},
    "prop_form": {"zh": "表达式里有不支持的写法。", "en": "the expression uses an unsupported form."},
    "prop_second": {"zh": "second 只能用在 repeated 为真的情形，请在 when 里加上 repeated。", "en": "second only exists when repeated is true. Add repeated to when."},
    "vacuous": {"zh": "没有任何一种情形满足 when，这个检查什么也没看。请放宽前提或改用已有的名字。", "en": "No scenario satisfies when, so nothing was checked. Loosen the premise or use the names listed."},
    "insensitive": {
        "zh": "在{matched}种情形下都成立，但代码换成另外{variants}种写法之后它依然成立，说明没有真正检验到这件事。请写得更具体。",
        "en": "It holds in {matched} scenarios, but still holds after {variants} different rewrites of the code, so it does not really test this. Make it more specific.",
    },
}


class Explained(ValueError):
    """带键的说明，可以按语言取文字。"""

    def __init__(self, key: str, **details):
        self.key, self.details = key, details
        super().__init__(self.text("zh"))

    def text(self, lang: str = "zh") -> str:
        return explain(self.key, lang, **self.details)


def explain(key: str, lang: str = "zh", **details) -> str:
    row = ERRORS[key]
    return (row.get(lang) or row["en"]).format(**details)


REPEAT_NOTE = {
    "zh": "# 你以为：同样的请求再来一次会被拦住，直接返回上次的结果",
    "en": "# you assumed: an identical second call is blocked and returns the previous result",
}


def say(key: str, lang: str, args: dict) -> tuple[str, str]:
    belief, fact = BELIEFS[key].get(lang) or BELIEFS[key]["en"]
    return belief.format(**args), fact.format(**args)
