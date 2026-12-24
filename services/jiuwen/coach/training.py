"""用agent_evolving的Trainer承载“提一条、试一试、留或退”。

发布版0.1.19.post3的候选挑选只看分数高低，没有准入检查，平手和碰了底线的也会留下。
这里在子类里补上，语义和上游#4723一致：不放行就退回上一版。等发布版带上它，可以直接换成Trainer(admission=...)。
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass

from openjiuwen.agent_evolving.dataset import Case, CaseLoader, EvaluatedCase
from openjiuwen.agent_evolving.evaluator import BaseEvaluator
from openjiuwen.agent_evolving.trainer.progress import Callbacks
from openjiuwen.agent_evolving.trainer.trainer import Trainer
from openjiuwen.core.operator.base import Operator, TunableSpec

from coach.crew import Compare, Crew, More, Pair, Rehearse, Session

HABITS = "interviewer/approaches"


class Habits(Operator):
    """正在用的面法。训练能动的只有这一处，留下哪几条、退回到哪一版都在这里。"""

    def __init__(self):
        self.kept: tuple[str, ...] = ()

    @property
    def operator_id(self):
        return HABITS

    def get_tunables(self):
        return {"kept": TunableSpec("kept", "discrete", "kept")}

    def get_state(self):
        return {"kept": list(self.kept)}

    def set_parameter(self, target, value):
        if target == "kept":
            self.kept = tuple(value)

    def load_state(self, state):
        self.kept = tuple(state["kept"])


class Bridge:
    """Trainer自己起事件循环，放在线程里跑。模型、总线和计量都在服务的循环里，过去办完再回来。"""

    def __init__(self):
        self.loop, self.calls, self.closed = asyncio.get_running_loop(), set(), False

    def _send(self, work):
        if self.closed:
            work.close()
            raise asyncio.CancelledError
        call = asyncio.run_coroutine_threadsafe(work, self.loop)
        self.calls.add(call)
        call.add_done_callback(self.calls.discard)
        return call

    async def there(self, work):
        return await asyncio.wrap_future(self._send(work))

    def wait(self, work):
        return self._send(work).result()

    def close(self):
        self.closed = True
        for call in list(self.calls):
            call.cancel()


class Interviewer:
    """被调整的对象。照着最新加的那一条，在一个真实时刻说一句话。

    有的时刻两次说的一样，或者说的是写好的转场话，比不出什么，就从备用的时刻里换一个。
    """

    def __init__(self, crew, bridge, cases):
        self.crew, self.bridge, self.cases, self.habits, self.spare = crew, bridge, cases, Habits(), {}

    def take(self, idea, slots):
        self.spare[idea] = iter(range(self.cases, slots)), slots

    def get_operators(self):
        return {HABITS: self.habits}

    async def invoke(self, inputs, session=None):
        idea, slot = self.habits.kept[-1], inputs["slot"]
        spare, slots = self.spare[idea]
        while slot is not None and slot < slots:
            got = (await self.bridge.there(self.crew.tell("rehearser", Rehearse(idea=idea, slot=slot))))["got"]
            if got.get("before") and not got.get("even"):
                return {**got, "slot": slot}
            slot = next(spare, None)
        return {}


class FromCoach:
    """更新者是教练：一轮只提一条，加在已经留下的那些上面。它拿不到分数。"""

    def __init__(self, crew, bridge, agent, session: Session):
        self.crew, self.bridge, self.agent, self.session, self.over = crew, bridge, agent, session, False

    def bind(self, operators, targets=None, **_):
        return int(HABITS in operators)

    def requires_forward_data(self):
        return False

    async def update(self, trajectories, evaluated_cases, config):
        while not self.over:
            message, self.session = self.session or More(), None
            found = await self.bridge.there(self.crew.tell("coach", message))
            if not found["idea"]:
                self.over = True
            elif found["slots"]:
                self.agent.take(found["idea"], found["slots"])
                return [{(HABITS, "kept"): (*self.agent.habits.kept, found["idea"])}]
        return []

    def get_state(self):
        return {"over": self.over}

    def load_state(self, state):
        self.over = state["over"]


class Blind(BaseEvaluator):
    """评估者是核对员和考官。先看有没有照着新面法变，变了的才请考官判。都是甲乙换位各判一次，两次选同一句才算数，现状记0.5。"""

    def __init__(self, crew, bridge, agent, wishes):
        self.crew, self.bridge, self.agent, self.wishes = crew, bridge, agent, wishes

    def evaluate(self, case, predict):
        return self.batch_evaluate([case], [predict])[0]

    def batch_evaluate(self, cases, predicts, num_parallel=1):
        return self.bridge.wait(self._all(cases, predicts))

    async def _all(self, cases, predicts):
        found = await asyncio.gather(*(self._one(c, p) for c, p in zip(cases, predicts, strict=True)), return_exceptions=True)
        wrong = [f for f in found if isinstance(f, BaseException)]
        if wrong and len(wrong) == len(found):
            raise wrong[0]
        return [EvaluatedCase(case=c, answer={}, score=0.5, reason="没有判成") if isinstance(f, BaseException) else f for c, f in zip(cases, found, strict=True)]

    async def _one(self, case, predict):
        before, after = predict.get("before"), predict.get("after")
        if not before or not after or predict.get("breach"):
            return EvaluatedCase(case=case, answer={}, score=0.5, reason=predict.get("breach") or "没有可比的两句")
        idea, slot = self.agent.habits.kept[-1], predict["slot"]

        async def twice(who, about, build):
            """换位各看一次。两次选的不是同一句，就当看不出来。"""
            async def look(first):
                pair = {"first": before, "second": after} if first == "before" else {"first": after, "second": before}
                seen = await self.crew.tell(who, build(**pair))
                await self.crew.events.put({"event": "vote", "about": about, "idea": idea, "slot": slot, "first": first, "pick": seen["pick"], "because": seen["because"]})
                return {"first": first, "second": "before" if first == "after" else "after"}.get(seen["pick"], "same")

            picks = set(await asyncio.gather(look("before"), look("after")))
            return picks.pop() if len(picks) == 1 else "same"

        shows = predict["shows"]
        if shows is None:
            shows = await twice("checker", "change", lambda **pair: Compare(how=self.crew.how[idea], **pair)) == "after"
        if not shows:
            return EvaluatedCase(case=case, answer={}, score=0.5, reason="没有照着变")
        # 两句长短差得多，考官会偏向长的那句，它的票不算数，就不问了。
        if not predict.get("judge", True):
            return EvaluatedCase(case=case, answer={}, score=0.5, reason="长短差得多，不请考官")
        better = await twice("examiner", "fit", lambda **pair: Pair(asked=predict["asked"], said=predict["said"], past=predict["past"], wishes=self.wishes, **pair))
        return EvaluatedCase(case=case, answer={}, score={"after": 1.0, "before": 0.0}.get(better, 0.5), reason="换位各判一次")


@dataclass(frozen=True)
class AdmissionDecision:
    """放不放行，和原因。与上游#4723同名同义。"""

    accepted: bool
    reason: str = ""


class AdmittingTrainer(Trainer):
    """每个候选先过准入。不放行就把操作数还原成上一版，后面的候选接着上一版试。"""

    def __init__(self, *, admission: Callable[[list[EvaluatedCase], list[EvaluatedCase]], AdmissionDecision], **options):
        super().__init__(**options)
        self.admission = admission

    def _select_best_candidate_on_val(self, *, agent, operators, candidates, val_cases):
        current = [EvaluatedCase(case=c, answer={}, score=0.5) for c in val_cases.get_cases()]
        best = 0.0, current
        for updates in candidates:
            before = self._snapshot_operators_state(operators)
            self.apply_updates(operators, updates)
            score, proposed = self.evaluate(agent, val_cases)
            if self.admission(current, proposed).accepted:
                best = score, proposed
            else:
                self._restore_operators_state(operators, before)
        return best


async def learn(crew: Crew, session: Session, *, wishes, slots, most) -> None:
    """跑完一场的学习。slots是一条要比几个时刻。能不能试用由业务后端按票裁定，这里照它说的留或退。"""
    bridge = Bridge()
    agent = Interviewer(crew, bridge, slots)

    def admission(current, proposed):
        found = bridge.wait(crew.ask_back("settle", idea=agent.habits.kept[-1]))
        return AdmissionDecision(bool(found["kept"]))

    trainer = AdmittingTrainer(updater=FromCoach(crew, bridge, agent, session), evaluator=Blind(crew, bridge, agent, wishes), callbacks=Callbacks(),
                               num_parallel=slots, early_stop_score=2.0, admission=admission)
    cases = CaseLoader([Case(inputs={"slot": n}, label={"slot": n}, case_id=f"{crew.key}-{n}") for n in range(slots)])
    try:
        await asyncio.to_thread(trainer.train, agent=agent, val_cases=cases, num_iterations=most)
    finally:
        bridge.close()
