/** 当场核对：说了一句跑一遍就知道对不对的话，后台真跑，面试不停。这里管什么时候去问、结论怎么说。 */
import type { CheckProgress, InterviewTurn, LiveCheck } from '../api';

/** 开场时本人留着这一项才记下。服务不会把它写进场次，只有这台浏览器知道。 */
export const checkKey = (sid: string) => 'lz.check.' + sid;

export const KINDS = { holds: '和你说的一致', fails: '和你说的不一样', partial: '大体对，有一种情形不一样' };
export const caseOf = (c: Pick<LiveCheck, 'scene' | 'when'>) => c.scene || c.when.join('，并且');
export const resultOf = (c: Pick<LiveCheck, 'outcome' | 'observed'>) => c.outcome || c.observed;

type Turn = Pick<InterviewTurn, 'live_check' | 'control' | 'next_action' | 'decision'>;
/** 面试官刚说出来的那次核对。提示、解释和想一想都还在这一问里，答了就收起。 */
export function toldNow(turns: Turn[]): LiveCheck | undefined {
  for (const t of [...turns].reverse()) {
    if (t.live_check) return t.live_check;
    if (!(t.control || t.next_action === 'wait' || t.decision?.help?.level || t.decision?.explain)) return;
  }
}

/** 派去跑了、但没有结论的几句。复盘里照实说有几句，不能只数有结论的。同一句话后来又说过、那次跑出来了的，不再算没结论。 */
export const unsettled = (sent: CheckProgress['items'], found: { id: string; text?: string; entry?: string }[] = []) =>
  sent.filter((item) => (item.state === 'quiet' || item.state === 'told')
    && !found.some((row) => row.id === item.id || (row.text === item.text && row.entry === item.entry)));
/** 一共派了几句，几句有结果，几句没有。 */
export function tally(found: number, open: number) {
  if (!open) return '你说的话里，有' + found + '句拿去真跑了一遍，结果都在下面。';
  if (!found) return '你说的话里，有' + open + '句拿去真跑了一遍，没跑出结论，不算对，也不算错。';
  return '你说的话里，有' + (found + open) + '句拿去真跑了一遍：' + found + '句有结果，有' + open + '句没跑出结论，不算对，也不算错。';
}

const FIRST = 3000, EVERY = 4000, WINDOW = 120_000;
type Item = CheckProgress['items'][number];
/** 每答一句看两分钟。跑没跑完都报同一句话，不透露结论已经有了；页面不可见时不去问。 */
export function watchChecks(read: () => Promise<CheckProgress>, show: (items: Item[]) => void, visible = () => !document.hidden) {
  let round = 0, until = 0, timer: ReturnType<typeof setTimeout> | undefined;
  const stop = () => { round++; clearTimeout(timer); };
  async function look(mine: number) {
    if (Date.now() >= until) return show([]);
    let wait = EVERY;
    if (visible()) {
      const now = await read().catch(() => undefined);
      if (mine !== round) return;
      if (!now) return show([]);
      show(now.items.filter((i) => i.state === 'running' || i.state === 'done'));
      // 不会再变了，就只等时间到了收起。
      if (!now.listening && !now.items.some((i) => i.state === 'running')) wait = Math.max(0, until - Date.now());
    }
    timer = setTimeout(() => void look(mine), wait);
  }
  return {
    start() {
      stop();
      until = Date.now() + WINDOW;
      const mine = round;
      timer = setTimeout(() => void look(mine), FIRST);
    },
    stop,
  };
}
