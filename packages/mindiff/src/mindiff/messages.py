"""误解与事实的说法。中文和英文各一份，键与占位符保持一致。"""

BELIEFS = {
    "boundary.closed": {
        "zh": ("`{a}`恰好等于`{b}`时不算", "`{a}`恰好等于`{b}`时也算，代码写的是`{op}`"),
        "en": ("`{a}` exactly equal to `{b}` does not count", "`{a}` exactly equal to `{b}` counts too; the code says `{op}`"),
    },
    "boundary.open": {
        "zh": ("`{a}`恰好等于`{b}`时也算", "`{a}`恰好等于`{b}`时不算，代码写的是`{op}`"),
        "en": ("`{a}` exactly equal to `{b}` counts too", "`{a}` exactly equal to `{b}` does not count; the code says `{op}`"),
    },
    "count.literal": {"zh": ("这里写的是`{new}`", "这里写的是`{old}`"), "en": ("it says `{new}` here", "it says `{old}` here")},
    "count.retry": {
        "zh": ("先试一次，再重试`{n}`次，总共`{n} + 1`次", "总共只试`{n}`次，第一次也算在内"),
        "en": ("one try plus `{n}` retries, `{n} + 1` in total", "`{n}` tries in total, the first one included"),
    },
    "count.more": {"zh": ("{total}执行`{n} + 1`次", "{total}执行`{n}`次"), "en": ("it runs `{n} + 1` times {total}", "it runs `{n}` times {total}")},
    "count.less": {"zh": ("{total}执行`{n} - 1`次", "{total}执行`{n}`次"), "en": ("it runs `{n} - 1` times {total}", "it runs `{n}` times {total}")},
    "count.slice": {
        "zh": ("切片会取到下标`{n}`这一项", "切片到下标`{n}`之前为止，不包含它"),
        "en": ("the slice includes index `{n}`", "the slice stops before index `{n}`"),
    },
    "logic.and": {"zh": ("几个条件满足其中一个就够", "`{cond}`要同时满足"), "en": ("any one of the conditions is enough", "all parts of `{cond}` must hold")},
    "logic.or": {"zh": ("几个条件要同时满足", "`{cond}`满足其中一个就够"), "en": ("all of the conditions must hold", "any one part of `{cond}` is enough")},
    "catch.wide": {
        "zh": ("任何异常都会在这里被接住", "只接住`{kinds}`，其他异常直接抛出"),
        "en": ("any exception is caught here", "only `{kinds}` is caught here; anything else propagates"),
    },
    "rethrow.swallowed": {
        "zh": ("异常接住之后就不再往外抛", "异常接住处理完，还会继续往外抛"),
        "en": ("the exception stops here", "it is raised again after handling"),
    },
    "rethrow.raised": {
        "zh": ("异常接住处理完，还会继续往外抛", "异常接住之后就不再往外抛"),
        "en": ("the exception is raised again after handling", "the exception stops here and is not raised again"),
    },
    "rethrow.returned": {
        "zh": ("出错会直接抛给调用方", "出错时异常被接住，改为返回结果"),
        "en": ("a failure is raised to the caller", "the exception is caught and a value is returned instead"),
    },
    "rethrow.continued": {
        "zh": ("出错会直接抛给调用方", "出错时异常被接住，继续下一轮"),
        "en": ("a failure is raised to the caller", "the exception is caught and the loop moves on"),
    },
    "loop.stop": {
        "zh": ("`{cond}`成立时整个循环停下", "`{cond}`成立时只跳过这一个，后面的继续"),
        "en": ("when `{cond}`, the whole loop stops", "when `{cond}`, only this item is skipped; the rest still run"),
    },
    "loop.skip": {
        "zh": ("`{cond}`成立时只跳过这一个，后面的继续", "`{cond}`成立时整个循环停下"),
        "en": ("when `{cond}`, only this item is skipped; the rest still run", "when `{cond}`, the whole loop stops"),
    },
    "loop.stop.here": {
        "zh": ("走到这里整个循环就停下", "走到这里只跳过当前这一个，后面的继续"),
        "en": ("the whole loop stops here", "only this item is skipped; the rest still run"),
    },
    "loop.skip.here": {
        "zh": ("走到这里只跳过当前这一个，后面的继续", "走到这里整个循环就停下"),
        "en": ("only this item is skipped; the rest still run", "the whole loop stops here"),
    },
    "divide.keep": {
        "zh": ("`{expr}`会保留小数", "`{expr}`是整除，小数部分直接丢掉"),
        "en": ("`{expr}` keeps its decimals", "`{expr}` is floor division; the fraction is dropped"),
    },
    "divide.floor": {"zh": ("`{expr}`会取整", "`{expr}`保留小数"), "en": ("`{expr}` is rounded down", "`{expr}` keeps its decimals")},
    "sort.up": {"zh": ("结果从小到大排", "结果从大到小排"), "en": ("sorted ascending", "sorted descending")},
    "sort.down": {"zh": ("结果从大到小排", "结果从小到大排"), "en": ("sorted descending", "sorted ascending")},
    "sort.none": {
        "zh": ("`{name}`按原来的顺序处理，不会先排序", "`{name}`会先排好序再处理"),
        "en": ("`{name}` is handled in its original order", "`{name}` is sorted before it is used"),
    },
    "sort.max": {"zh": ("这里取的是较大的那个", "`{expr}`取的是较小的那个"), "en": ("it takes the larger one here", "`{expr}` takes the smaller one")},
    "sort.min": {"zh": ("这里取的是较小的那个", "`{expr}`取的是较大的那个"), "en": ("it takes the smaller one here", "`{expr}` takes the larger one")},
    "missing.raises": {
        "zh": ("没有`{item}`时会报错", "没有`{item}`时得到`{default}`，不会报错"),
        "en": ("a missing `{item}` raises an error", "a missing `{item}` gives `{default}`; nothing is raised"),
    },
    "missing.none": {
        "zh": ("没有`{item}`时得到`None`", "没有`{item}`时直接抛`KeyError`"),
        "en": ("a missing `{item}` gives `None`", "a missing `{item}` raises `KeyError`"),
    },
    "timeout.absent": {
        "zh": ("`{call}`没有设置超时，会一直等", "`{call}`设置了`timeout={value}`，超时会抛异常"),
        "en": ("`{call}` has no timeout, so it waits forever", "`{call}` sets `timeout={value}`, so it raises when time runs out"),
    },
    "timeout.present": {
        "zh": ("`{call}`一直没响应时，等一会儿就会超时报错", "`{call}`这一行没有传`timeout`。客户端本身也没配置的话，会一直等下去"),
        "en": ("if `{call}` never answers, it times out", "no `timeout` is passed to `{call}`; unless the client sets one, it waits forever"),
    },
    "guard.raise": {"zh": ("`{cond}`成立时也照常往下走", "`{cond}`成立时直接报错"), "en": ("it carries on even when `{cond}`", "when `{cond}`, it raises")},
    "guard.return": {"zh": ("`{cond}`成立时也照常往下走", "`{cond}`成立时提前返回"), "en": ("it carries on even when `{cond}`", "when `{cond}`, it returns early")},
    "guard.continue": {"zh": ("`{cond}`成立时也照常处理", "`{cond}`成立时跳过这一个"), "en": ("it handles the item even when `{cond}`", "when `{cond}`, it skips this item")},
    "guard.break": {"zh": ("`{cond}`成立时循环还会继续", "`{cond}`成立时停止循环"), "en": ("the loop goes on even when `{cond}`", "when `{cond}`, it stops the loop")},
    "guard.extra": {
        "zh": ("满足`{cond}`时不会多做什么", "满足`{cond}`时还会执行`{what}`"),
        "en": ("nothing extra happens when `{cond}`", "when `{cond}`, it also runs `{what}`"),
    },
    "guard.branch": {
        "zh": ("没有单独处理`{cond}`这种情况", "满足`{cond}`时单独处理"),
        "en": ("`{cond}` gets no special handling", "`{cond}` is handled separately"),
    },
    "concurrent.sequential": {
        "zh": ("`{what}`一件做完再做下一件", "`{what}`是同时发起的，不用等前一件做完"),
        "en": ("`{what}` runs one after another", "`{what}` all start at once without waiting for each other"),
    },
    "concurrent.together": {
        "zh": ("`{what}`是同时发起的", "`{what}`一件做完才做下一件"),
        "en": ("`{what}` all start at once", "`{what}` runs one after another"),
    },
    "concurrent.unlimited": {
        "zh": ("同时进行的数量没有限制", "`{what}`限制了同时能进行几件"),
        "en": ("nothing limits how many run at once", "`{what}` limits how many run at once"),
    },
    "falsy.wide": {
        "zh": ("`{name}`是空字典、空串或`0`时也算没有", "只有`{name}`是`None`才算没有，空字典、空串和`0`都算有"),
        "en": ("an empty or zero `{name}` also counts as missing", "only `None` counts as missing; an empty or zero `{name}` counts as present"),
    },
    "falsy.narrow": {
        "zh": ("只有`{name}`是`None`才算没有", "`{name}`是空字典、空串或`0`时也算没有"),
        "en": ("only `None` counts as missing", "an empty or zero `{name}` also counts as missing"),
    },
    "negate": {"zh": ("`{cond}`不成立时才走这里", "`{cond}`成立时才走这里"), "en": ("this runs when `{cond}` is false", "this runs when `{cond}` is true")},
    "order": {"zh": ("先`{second}`，再`{first}`", "先`{first}`，再`{second}`"), "en": ("`{second}` happens before `{first}`", "`{first}` runs first, then `{second}`")},
    "drop": {"zh": ("没有`{what}`这一步", "这里会执行`{what}`"), "en": ("`{what}` is not called here", "`{what}` is called here")},
    "drop.state": {
        "zh": ("这里没有把`{slot}`设成`{value}`", "这里会把`{slot}`设成`{value}`"),
        "en": ("`{slot}` is not touched here", "`{slot}` is set to `{value}` here"),
    },
    "drop.tally": {"zh": ("`{slot}`不会累计", "`{slot}`每次都会累计"), "en": ("`{slot}` does not add up", "`{slot}` adds up every time")},
    "evict.newest": {"zh": ("腾位置时先去掉最新放进去的", "腾位置时先去掉最早放进去的"), "en": ("the newest entry goes first", "the oldest entry goes first")},
    "evict.used": {
        "zh": ("用过一次就重新排到最后，先去掉最久没用的", "只看放进去的先后，用过也不往后排"),
        "en": ("using an entry moves it to the back, so the least recently used goes first", "only insertion order counts; using an entry does not move it"),
    },
    "evict.placed": {
        "zh": ("只看放进去的先后，用过也不往后排", "用过一次就重新排到最后，先去掉最久没用的"),
        "en": ("only insertion order counts; using an entry does not move it", "using an entry moves it to the back, so the least recently used goes first"),
    },
    "scope.shared": {"zh": ("不同的`{name}`合在一起算", "按`{name}`分开算"), "en": ("all values of `{name}` share one record", "each `{name}` has its own record")},
    "guard.always": {
        "zh": ("不管`{cond}`成不成立，都会执行`{what}`", "只有满足`{cond}`时才执行`{what}`"),
        "en": ("`{what}` runs whether or not `{cond}`", "`{what}` runs only when `{cond}`"),
    },
    "empty.param": {
        "zh": ("`{name}`为空时直接返回`{value}`", "没有检查`{name}`是否为空"),
        "en": ("an empty `{name}` returns `{value}` right away", "nothing checks whether `{name}` is empty"),
    },
    "empty.result": {
        "zh": ("`{call}`返回空结果时直接返回`None`", "`{call}`返回空结果时没有单独处理"),
        "en": ("if `{call}` finds nothing, it returns `None`", "nothing handles `{call}` finding nothing"),
    },
    "swallow": {
        "zh": ("`{call}`失败时会被接住，返回`None`", "`{call}`失败时，异常直接抛给调用方"),
        "en": ("if `{call}` fails, it is caught and `None` is returned", "if `{call}` fails, the exception reaches the caller"),
    },
    "copied": {"zh": ("直接在传入的`{name}`上改", "先复制一份再改，传入的`{name}`不变"), "en": ("it changes the `{name}` you pass in", "it copies `{name}` first and leaves yours untouched")},
    "alias": {"zh": ("传入的`{name}`不会被改动", "会直接改动调用方传入的`{name}`"), "en": ("the `{name}` you pass in is left untouched", "the caller's `{name}` is modified in place")},
    "borrowed": {
        "zh": ("`{name}`是从`{source}`复制出来的，改它不影响`{source}`", "`{name}`就是`{source}`本身，改了`{name}`，`{source}`也跟着变"),
        "en": ("`{name}` is a copy, so changing it leaves `{source}` alone", "`{name}` is `{source}` itself, so changing one changes the other"),
    },
    "cloned": {
        "zh": ("`{name}`就是`{source}`本身，改了`{name}`，`{source}`也跟着变", "`{name}`是从`{source}`复制出来的，改它不影响`{source}`"),
        "en": ("`{name}` is `{source}` itself, so changing one changes the other", "`{name}` is a copy, so changing it leaves `{source}` alone"),
    },
    "handed": {
        "zh": ("返回的是一份新的，拿到后怎么改都不影响`{name}`", "返回的就是`{name}`本身，拿到后改了它，下次调用用的也变了"),
        "en": ("it returns a copy, so the caller can change it freely", "it returns `{name}` itself, so whatever the caller changes shows up in the next call"),
    },
    "fresh": {
        "zh": ("返回的就是`{name}`本身，拿到后改了它，下次调用用的也变了", "返回的是复制出来的一份，拿到后怎么改都不影响`{name}`"),
        "en": ("it returns `{name}` itself, so whatever the caller changes shows up in the next call", "it returns a copy, so the caller can change it freely"),
    },
    "shared": {
        "zh": ("不传`{name}`时，每次都从空的开始", "默认的`{name}`只创建一次，多次调用共用同一个"),
        "en": ("without `{name}`, every call starts empty", "the default `{name}` is created once and shared by all calls"),
    },
    "repeat": {
        "zh": ("同样的请求再来一次会直接返回上次的结果", "同样的参数再调用一次，函数会重新执行"),
        "en": ("an identical second call returns the previous result immediately", "the function runs again on a second call with the same arguments"),
    },
    "normalize": {
        "zh": ("`{name}`的大小写和首尾空格会被忽略", "`{name}`按原样比较，大小写和空格都算不同"),
        "en": ("case and surrounding spaces in `{name}` are ignored", "`{name}` is compared as is; case and spaces matter"),
    },
    "tidy.lower": {"zh": ("{name}里的大小写原样保留", "{name}会统一换成小写"), "en": ("{name} keeps its letter case", "{name} is turned into lower case")},
    "tidy.upper": {"zh": ("{name}里的大小写原样保留", "{name}会统一换成大写"), "en": ("{name} keeps its letter case", "{name} is turned into upper case")},
    "tidy.strip": {"zh": ("{name}首尾的空格原样保留", "{name}首尾的空格会去掉"), "en": ("{name} keeps its surrounding spaces", "surrounding spaces are removed from {name}")},
}

ERRORS = {
    "too_big": {"zh": "文件超过200KB，请选取其中一个模块。", "en": "The file is over 200 KB. Pick a single module."},
    "syntax": {"zh": "第{line}行有语法错误，先修好再来。", "en": "Syntax error on line {line}. Fix it first."},
    "unparsable": {"zh": "这段代码无法解析，请检查是否粘贴完整。", "en": "This code cannot be parsed. Check that it was pasted in full."},
    "not_found": {"zh": "没有在这份代码里找到{entry}。", "en": "{entry} was not found in this code."},
    "too_slow": {"zh": "这个函数运行太久，没能在时限内完成探查。换一个更短的函数试试。", "en": "This function took too long to explore. Try a shorter one."},
    "crashed": {"zh": "这段代码没能在受限的进程里跑起来。换一个函数，或只保留相关部分再试。", "en": "This code could not run in the restricted process. Try another function, or keep only the relevant part."},
    "flat": {"zh": "这个函数没有分支、循环或外部调用，没有容易记错的地方。换一个更有逻辑的函数。", "en": "No branches, loops or outside calls here, so there is little to misremember. Try a function with more logic."},
    "no_split": {"zh": "没有找到能让不同理解分出高下的输入。换一个有分支或外部调用的函数。", "en": "No input separates the different readings. Try a function with branches or outside calls."},
    "opaque": {"zh": "它交回的是函数、类或生成器这类东西，只看交回来的看不出会做什么，没法拿来核对。换成里面真正干活的函数。", "en": "It hands back a function, a class or a generator, and that alone does not show what it does. Try the function that does the work."},
    "no_scenario": {"zh": "没有找到可以运行的场景。", "en": "No runnable scenario was found."},
    "internal": {"zh": "第{line}行访问了解释器内部属性{name}，为了安全不会执行。", "en": "Line {line} touches the interpreter internal {name}, so it will not be run."},
    "special": {"zh": "第{line}行使用了特殊名称{name}，为了安全不会执行。", "en": "Line {line} uses the special name {name}, so it will not be run."},
    "dynamic": {"zh": "第{line}行使用了{name}，不能安全执行。", "en": "Line {line} uses {name}, which cannot be run safely."},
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
    "prop_empty": {"zh": "{label}不能为空。没有前提时写 True。", "en": "{label} cannot be empty. Write True when there is no premise."},
    "edit_missing": {"zh": "代码里找不到old写的这几行。请从代码里原样照抄。", "en": "The lines in old are not in the code. Copy them exactly."},
    "edit_twice": {"zh": "old写的这几行在代码里出现了不止一次。多抄一行上下文，让它只对应一处。", "en": "The lines in old appear more than once. Include one more line so they point to a single place."},
    "edit_long": {"zh": "改得太多。最多动{most}行，只改让人误会的那一处。", "en": "Too much is changed. Touch at most {most} lines, only the misread spot."},
    "edit_same": {"zh": "改完和原来的代码是一回事。", "en": "The edited code is the same as before."},
    "edit_syntax": {"zh": "改完有语法错误：{detail}", "en": "The edited code has a syntax error: {detail}"},
    "edit_signature": {"zh": "不要改函数的名字和参数。", "en": "Do not change the function's name or parameters."},
    "edit_unsafe": {"zh": "改完的代码不能在受限的进程里执行，换一种写法。", "en": "The edited code cannot run in the restricted process. Write it another way."},
    "edit_idle": {"zh": "改完以后，已经跑过的情形里表现和原来完全一样，没有改变任何结果。", "en": "After the edit every known scenario still behaves the same, so nothing changed."},
    "prop_long": {"zh": "{label}太长，请写成更直接的条件。", "en": "{label} is too long. Write a more direct condition."},
    "prop_syntax": {
        "zh": "{label}不是合法的Python表达式：{text}。“如果A就B”要把A写进when，或者写成 (not A) or B。",
        "en": "{label} is not a valid Python expression: {text}. Put the condition in when, or write (not A) or B.",
    },
    "prop_node": {"zh": "{label}里不能使用{name}。", "en": "{name} is not allowed in {label}."},
    "prop_name": {"zh": "{label}用了不认识的名字{name}。", "en": "{label} uses an unknown name: {name}."},
    "prop_read": {"zh": "不能读取 .{name}", "en": "cannot read .{name}"},
    "prop_literal": {"zh": "{name}的参数要写成带引号的名字。", "en": "{name} takes a quoted name."},
    "prop_unknown": {"zh": "{kind}里的{name}不存在。可以用的名字：{options}", "en": "{name} in {kind} does not exist. Available names: {options}"},
    "prop_eval": {"zh": "求值失败：{detail}", "en": "evaluation failed: {detail}"},
    "prop_form": {"zh": "表达式里有不支持的写法。", "en": "the expression uses an unsupported form."},
    "prop_inert": {
        "zh": "expect只说了输入，没有说程序会做什么。写上返回值、调用次数、抛出的异常这类看得见的表现；原话要是在说输入为什么取这个值，就回答不能检查。",
        "en": "expect only talks about inputs. Say what the program does: its result, calls or exception. If the claim is about why an input has that value, it cannot be checked.",
    },
    "lab_big": {"zh": "examples太多或太大。最多4组，每组只给必要的输入。", "en": "Too many or too large examples. At most 4, with only the inputs that matter."},
    "prop_second": {"zh": "second 只能用在 repeated 为真的情形，请在 when 里加上 repeated。", "en": "second only exists when repeated is true. Add repeated to when."},
    "unknown_scenario": {"zh": "部分情形的输入或结果未知，不能确定前提或结论是否成立。", "en": "Some inputs or results are unknown, so the premise or conclusion cannot be determined."},
    "vacuous": {"zh": "没有任何一种情形满足 when，这个检查什么也没看。请放宽前提，或者在 examples 里自己给出满足前提的输入。", "en": "No scenario satisfies when, so nothing was checked. Loosen the premise, or supply inputs that satisfy it in examples."},
    "prop_always": {
        "zh": "{label}里写了“{text}”，这样永远是同一个结果，等于什么都没查。请去掉它。",
        "en": "{label} contains '{text}', which always gives the same answer, so nothing is checked. Remove it.",
    },
    "prop_mixed": {
        "zh": "repeated、second 说的是同样的参数调用两次，earlier、total、waited 说的是一连串调用，一条检查只能用其中一种。",
        "en": "repeated and second describe two identical calls; earlier, total and waited describe a series of calls. Use only one kind in a check.",
    },
    "lab_form": {"zh": "examples里的{name}格式不对。args、returns、raises写成字典，before写成由这样的调用组成的列表。", "en": "{name} in examples has the wrong shape. args, returns and raises are objects, before is a list of such calls."},
    "lab_name": {"zh": "examples里的{name}摆不了：{why}。可以摆的：{options}", "en": "{name} in examples cannot be set: {why}. What can be set: {options}"},
    "lab_long": {"zh": "before太长。最多{steps}步、一共{calls}次调用，把上限调小一点再试。", "en": "before is too long: at most {steps} steps and {calls} calls in total. Try smaller limits."},
    "no_method": {"zh": "没有叫{name}的方法。可以调用的：{options}", "en": "There is no method {name}. Available: {options}"},
    "vacuous_series": {
        "zh": "没有哪一连串调用满足 when，这个检查什么也没看。请在 examples 里用 before 依次安排之前的几次调用，凑出满足前提的情形。",
        "en": "No series of calls satisfies when, so nothing was checked. Use before in examples to arrange the earlier calls.",
    },
    "no_crowd": {"zh": "这段代码不是async的，没法安排几个调用同时进行。原话非要同时来才分得出对错时，就回答不能检查。", "en": "This code is not async, so calls cannot be arranged at the same time. If only simultaneous calls could tell, answer that it cannot be checked."},
    "insensitive": {
        "zh": "在{matched}种情形下都成立，但代码换成另外{variants}种写法之后它依然成立，说明没有真正检验到这件事。请写得更具体，或者在 examples 里给出能分出对错的输入。",
        "en": "It holds in {matched} scenarios, but still holds after {variants} different rewrites of the code, so it does not really test this. Make it more specific, or supply inputs in examples that would tell right from wrong.",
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
