/** 试看页自带的一小段“后端”。接口和backend/proofpilot/api/routers/mind.py一致，只有现成的几道题，记录只在这一页里。 */
import type { Sample, Say, Session, Trace } from '../product/mind';
import { conclude, coverage, history, nextQuestion, verdict, type Choice, type Deck, type Reply } from './engine.ts';

type Round = { id: string; name: string; deck: Deck; mode: Session['mode']; answers: Reply[]; done: boolean };
type Body = Partial<{ sample: string; mode: Session['mode']; choice: Choice; sure: boolean; peeked: boolean; plain: boolean; scenario: number; version: Trace['version'] }>;

export function createServer(samples: Sample[], load: (name: string) => Promise<Deck>) {
  const rounds = new Map<string, Round>();
  const wording = ({ deck, answers, done }: Round): Say | null => {
    const asked = done ? undefined : nextQuestion(deck, answers);
    return (asked && deck.scenarios[asked.scenario].says[asked.options.map((o) => o.id).join()]) || null;
  };
  function view({ id, name, deck, mode, answers, done }: Round): Session & { lang: string } {
    const { entry } = samples.find((s) => s.name === name)!;
    const seen = {
      id, state: done ? 'done' : 'asking', title: entry, entry, lang: 'zh', mode, mission_id: null, origin: { kind: 'sample', name, path: deck.path },
      code: deck.code, explored: deck.explored, versions: deck.variants.length, skipped: deck.skipped, answered: answers.length, focus: [], retest_of: null,
    } as const;
    if (!done) return { ...seen, focus: [], question: nextQuestion(deck, answers)!, words: true };
    return { ...seen, focus: [], verdict: verdict(deck, answers), history: history(deck, answers), coverage: coverage(deck, answers), resolution: null };
  }
  function open(name: string, deck: Deck, mode: Session['mode']) {
    const round: Round = { id: 'r' + (rounds.size + 1), name, deck, mode, answers: [], done: false };
    rounds.set(round.id, round);
    return view(round);
  }
  function answer(round: Round, { choice, sure, peeked, plain }: Body) {
    const { scenario, options } = nextQuestion(round.deck, round.answers)!;
    const say = (plain && wording(round)) || undefined;
    round.answers.push({ scenario, options: options.map((o) => o.id), choice: choice!, sure: !!sure, peeked: !!peeked, say });
    round.done = !nextQuestion(round.deck, round.answers);
    return view(round);
  }
  /** 走过的行是导出时真跑记下的，这里照着放，不现场执行。 */
  function replay({ deck, answers }: Round, scenario: number, version: Trace['version']): Trace {
    const row = deck.scenarios[scenario];
    if (version === 'real') return { scenario, version, lines: row.lines, code: deck.code.text };
    const mine = conclude(deck, answers).variant!;
    const code = deck.variants[mine].diff.filter((line) => line.kind !== 'real').map((line) => line.text).join('\n');
    return { scenario, version, lines: row.cells.find(([v]) => v === mine)![2], code };
  }
  return async function request(path: string, init?: RequestInit): Promise<unknown> {
    const body: Body = init?.body ? JSON.parse(init.body as string) : {};
    if (path === '/api/mind/samples') return { items: samples };
    const [, id, act] = /^\/api\/mind\/sessions(?:\/(\w+)\/(\w+))?/.exec(path) ?? [];
    if (!id && body.sample) return open(body.sample, await load(body.sample), body.mode ?? 'closed');
    const round = rounds.get(id);
    if (round && act === 'words') return { say: wording(round) };
    if (round && act === 'answers') return answer(round, body);
    if (round && act === 'finish') return (round.done = true), view(round);
    if (round && act === 'again') return open(round.name, round.deck, body.mode ?? 'open');
    if (round && act === 'run') return replay(round, body.scenario!, body.version!);
    throw new Error('试看页没有这一项。装到自己电脑上就有。');
  };
}
