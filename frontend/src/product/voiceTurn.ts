import { compactSpeech, isAcknowledgement, VoiceFloor } from '../voiceFloor.ts';

export type Recognition = {
  type: 'start' | 'end' | 'partial' | 'final';
  id?: string;
  text?: string;
  begin?: number;
  end?: number;
};

type Segment = {
  text: string;
  complete: boolean;
  revisedShort: boolean;
  replyRequested: boolean;
  overlap: boolean;
  floor: VoiceFloor;
  // 什么时候开的口。服务没给时刻，就按收到第一个字往前推。
  opened: number;
  leaked: boolean;
  begin?: number;
  end?: number;
};

const wordsOf = (text: string) => text.toLowerCase().match(/[一-鿿]|[a-z0-9]+/g) ?? [];

/** heard整段都能在said里找到，容许听错几个字。中文按字比，英文按词比。 */
function quotes(heard: string[], said: string[]) {
  let row = new Array<number>(said.length + 1).fill(0);
  heard.forEach((word, i) => {
    const next = [i + 1];
    said.forEach((other, j) => next.push(Math.min(row[j + 1] + 1, next[j] + 1, row[j] + (word === other ? 0 : 1))));
    row = next;
  });
  return Math.min(...row) <= Math.floor(heard.length / (heard.length < 6 ? 4 : 3));
}

function asksForReply(text: string, words: string) {
  // 听写偶尔把二选一的澄清问题写成陈述句。只认可明确指向面试官的提问或明确结束语。
  return (
    /(?:能否|可否|可以|能请|能不能|请您|请问|您能).{2,}[？?]$/.test(text) ||
    /您(?:刚才)?(?:问的是|想听|想了解|指的是).{2,}还是.{2,}$/.test(words) ||
    /^(?:我(?:已经)?(?:说|讲|回答)完了|我的回答到此结束|以上就是我的回答)$/.test(words)
  );
}

// 一个听写连接内，先开始的片段先交给草稿。已确认的结果不能再被局部假设覆盖。
export class VoiceTurn {
  revisedShort = false;
  replyRequested = false;
  /** 刚收下的这句话在音频里的结束时刻。 */
  ended?: number;
  private segments = new Map<string, Segment>();
  private consumed = new Set<string>();
  private boundary = 0;
  private sentMs = 0;
  // 面试官正在念、或刚念完的那句。leaked表示这一句已经漏进来过。
  private playback?: { words: string[]; from: number; to: number; leaked: boolean };

  get waiting() {
    return this.segments.size > 0;
  }

  frame(bytes: number) {
    // 与上行的16kHz单声道PCM共用时钟，包括静音帧。
    this.sentMs += bytes / 32;
  }

  /** 音频里的这个时刻到现在过了多久。服务没给时刻就不猜。 */
  since(at?: number) {
    return typeof at !== 'number' || !this.sentMs ? undefined : Math.max(0, this.sentMs - at);
  }

  /** 面试官出声了。没戴耳机时，这些话会漏进麦克风。 */
  play(text: string) {
    this.playback = { words: wordsOf(text), from: this.sentMs, to: Infinity, leaked: false };
  }

  played() {
    if (this.playback) this.playback.to = Math.min(this.playback.to, this.sentMs);
  }

  // 回声消除刚开始那一下常常漏。整段都是题面里的话，又和播报同起同落，才算漏音；字太少还分不清时给undefined。
  // 本人复述题目时后面会有自己的话，整句留下，不剪重合的那段：剪错会丢他的话，多几个字只是啰嗦。
  private echoed(item: Segment, text: string, msg: Recognition) {
    const said = this.playback, words = wordsOf(text), final = msg.type === 'final';
    if (!said || !words.length || item.opened < said.from - 300 || item.opened > said.to + 300) return false;
    // 提前答一句“悲观锁”，收尾会比播报晚。
    const within = (msg.end || this.sentMs - 750) <= said.to + (said.leaked || words.length >= 4 ? 300 : 0);
    // 题面才念一秒半，本人还不可能在复述它。
    const early = said.leaked || item.opened < said.from + 1500;
    if (within && quotes(words, said.words)) return early || words.length >= 6 ? true : final ? false : undefined;
    return within && early && !final && words.length < 4 ? undefined : false;
  }

  /** 到此为止的都不要了。ago往前留一段：刚开了口、字还没到的话仍然收。 */
  discard(ago = 0) {
    for (const id of this.segments.keys()) this.consumed.add(id);
    this.segments.clear();
    this.revisedShort = false;
    this.replyRequested = false;
    this.boundary = Math.max(this.boundary, this.sentMs - ago);
  }

  receive(msg: Recognition, playing: boolean, blocked: boolean) {
    const id = msg.id || '';
    const begin = typeof msg.begin === 'number' ? msg.begin : undefined;
    if (blocked || (begin !== undefined && begin < this.boundary)) {
      if (id) this.consumed.add(id);
      return;
    }
    const previous = this.segments.get(id);
    if (previous?.complete || (id && this.consumed.has(id))) return;
    const segment = previous ?? {
      text: '',
      complete: false,
      revisedShort: false,
      replyRequested: false,
      overlap: playing,
      floor: new VoiceFloor(),
      opened: begin ?? this.sentMs - 300,
      leaked: false,
      begin,
    };
    this.segments.set(id, segment);
    if (msg.type === 'start' || msg.type === 'end') return { signal: true } as const;

    const text = msg.text?.trim() || '';
    segment.opened = begin ?? segment.opened;
    const echo = this.echoed(segment, text, msg);
    if (echo) segment.leaked = true;
    if (echo && msg.type === 'final') this.playback!.leaked = true;
    const ack = echo || (segment.overlap && isAcknowledgement(text));
    // 短暂的中间结果可能继续长成附和。复用现有接话判断，终稿保留所有非附和原话。
    const interrupt = !!text && echo === false && (msg.type === 'final' ? !ack : segment.floor.text(text));
    // 极短的思考声有时会被终稿改成完整短句。仅延长停顿，不用中间假设替换原话。
    if (msg.type === 'final' && segment.text) {
      const interim = compactSpeech(segment.text);
      const final = compactSpeech(text);
      const thinking = /^(?:等|让我|容我|我[先再]?(?:想|考虑|思考|理|捋)|我还没)/.test(interim);
      segment.revisedShort =
        interim.length >= 2 && final.length <= (thinking ? 10 : 6) && !/[？?]$/.test(text) && !final.startsWith(interim);
      segment.replyRequested = interim === final && asksForReply(text, final);
    }
    segment.text = ack || echo === undefined ? '' : text;
    segment.complete = msg.type === 'final';
    segment.begin ??= begin;
    segment.end = msg.end;
    const committed: string[] = [];
    let partial = '';
    let waiting = false;
    const ordered = Array.from(this.segments);
    if (ordered.every(([, item]) => item.begin !== undefined)) {
      ordered.sort((a, b) => a[1].begin! - b[1].begin!);
    }
    for (const [key, item] of ordered) {
      if (!item.complete) waiting = true;
      if (waiting) {
        partial += item.text;
        continue;
      }
      this.segments.delete(key);
      if (key) this.consumed.add(key);
      if (item.begin !== undefined) this.boundary = Math.max(this.boundary, item.begin);
      if (item.text) {
        committed.push(item.text);
        this.ended = item.end;
        this.revisedShort = item.revisedShort;
        this.replyRequested = item.replyRequested;
      }
    }
    // leaked：这一段开头是漏音，本人是后来才开口的。
    return { signal: false, ack, text, interrupt, leaked: segment.leaked, committed, partial } as const;
  }
}

// “等等”“等会儿”也常出现在正经句子里，只有单独成一小句才算在卡壳。口径与后端trailing_pause一致。
const PAUSE_CLAUSE =
  /(?:^|[，,。！？!?；;…\n])\s*(?:(?:嗯+|呃+|啊|那个|这个|好|不好意思|你|您|请|先)[，, ]*)*(?:我)?(?:等等|等会儿?(?:再说)?|还没想好)(?:吧|啊|哈)?[。，、！？!?,.…\s]*$/;

/** 末音落在什么时候。近期测到的人声最准；说得轻、终稿来得晚时用听写给的句末时刻，都没有就从终稿算起。 */
export function lastWordAt(started: number, voice: number, ended = 0) {
  return (voice > 0 && started - voice <= 2400 ? voice : ended) || started;
}

// 最终转写只表示当前识别片段闭合。音量能推迟交卷，不能作为交卷依据。
export function submissionPlan(
  text: string,
  started: number,
  now: number,
  signal: number,
  voice: number,
  revisedShort = false,
  replyRequested = false,
  longPause = false,
  // 从末音算起至少要静多久。
  hold = 0,
  // 听写给的句末时刻，没有就给0。
  ended = 0,
) {
  const thinking =
    /(我想想|我想一下|再想(?:想|一下|一想)|等一下|稍等|让我想|嗯+|呃+|然后|因为|比如|第一点|接下来|我的意思是|那个|还有|就是说)[。，、！？…\s]*$/.test(
      text,
    ) || PAUSE_CLAUSE.test(text);
  // 听写会给引子补句号。只看末尾尚未展开的部分，避免上一句阻止后续的完整答案提交。
  const tail = text.replace(/[，。！、：,.:!\s]+$/, '').split(/[，。.!！,、]/).at(-1)!.trim();
  const outline =
    /分[一二两三四五几1-5]个?(?:点|方面|部分|步骤)来?(?:说|讲|回答)$/.test(tail) ||
    /^第[一二三四五1-5](?:点|步)?$/.test(tail);
  const adding = /^(?:我[想来]?)?[再先]?(?:补充|解释|说明|展开|说|讲)一下$/.test(tail);
  if (thinking || outline || adding || /(?:…|\.{3})[。！？\s]*$/.test(text)) return { delay: null, preparable: false };

  // 简短的开场提示也可能独立成句，给一次额外停顿，仍允许自然交卷。
  const complete = /[。！？.!?]$/.test(text);
  const intro =
    /^(?:我[想来]?)?先(?:说|讲|谈|介绍|解释|说明)一下[^？?]{1,10}$/.test(tail) ||
    /^(?:让我|等我|我)?(?:先|再)?(?:换(?:个|一种)说法|[理捋]一下思路)$/.test(tail) ||
    /^(?:我(?:的)?|这件事|具体)?(?:理解|想法|情况|回答|思路|做法)?是这样的$/.test(tail) ||
    (complete && /^.{0,12}(?:有|分为?|分成|包括|说|讲)(?:以下|这么)?[一二两三四五几1-5](?:个|种|项|条|点|步)(?:主要|具体|关键|不同)?(?:原因|步骤|问题|方面|部分|考虑|要点|细节|理由|思路|方法|方案|风险)?$/.test(tail));
  let pause = intro || revisedShort ? 2800 : complete ? 1250 : 2300;
  const quiet = lastWordAt(started, voice, ended);
  // 终稿到达前，麦克风已连续送出一段静音。只给知道末音在哪的完整句计入这段等待。
  // 至少留600ms扫一眼转写、来得及点修正，也接得上下一口气；后来出现的音量仍能推迟提交，旧片段和单帧噪声不能加速。
  if (complete && !intro && !revisedShort && quiet < started && signal <= started) {
    // 一句很短的分工介绍常被识别器提前补上句号，后面才是具体动作。
    // 只对尚未展开的片段保留接话时间，明确提问、结束语和多分句回答沿用正常节奏。
    const lead = !replyRequested && [...tail].length <= 16 && compactSpeech(text) === compactSpeech(tail) &&
      /^(?:我|本人|我们)(?:当时|主要|只|具体|在项目里|这边)?(?:负责|做的?是|参与|分工是|处理的是|关注的是)/.test(tail) &&
      !/[？?]$/.test(text);
    const silence = replyRequested ? 1100 : lead ? 2550 : 1250;
    pause = Math.max(lead ? 1500 : 600, silence - (started - signal));
  }
  // 主动给自己留时间时，从这一段的终稿开始等待。明确请面试官回答仍按正常节奏。
  const extended = longPause && !replyRequested;
  const due = Math.max(started + (extended ? 4000 : pause), signal + 240, voice + 1100, quiet + hold);
  // 一直有声音却没有新的字，多半是键盘或旁人。再等五秒还没有，就照样交，不让人干等。
  const rest = started + (extended ? 11000 : 8200) + hold - now;
  if (due > now && rest <= 5000) return { delay: Math.max(0, Math.ceil(Math.min(due - now, rest))), preparable: false, rest };
  // 较短片段即使被听写加上句号，也可能只是下一句的引子；只限制预备，不改变交卷。
  return { delay: Math.max(0, Math.ceil(due - now)), preparable: complete && !intro && !revisedShort && [...tail].length >= 6 };
}

// 维持原有交卷计时契约；预备资格与同一判定共享，不另设关键词规则。
export function submissionDelay(...args: Parameters<typeof submissionPlan>) {
  return submissionPlan(...args).delay;
}

// ASR关段往往晚于本地末音。只复用已观测到的安静时间，不更改正式交卷的保护窗口。
export function preparationDelay(now: number, lastSignal: number, remaining?: number) {
  // 留出音频帧交付时间。用户选择长停顿时，最后一秒才允许准备，以免刚停下就送出草稿。
  const observed = lastSignal > 0 && lastSignal <= now ? Math.max(0, now - lastSignal - 80) : 0;
  return Math.max(0, 120 - observed, (remaining ?? 0) - 1000);
}

// 80ms整包尚未上报时，再看一次最近32ms的本机采样。只允许推迟提交，不据此判断说完。
export function resumedSpeech(samples: Float32Array, background: number) {
  let power = 0;
  for (const sample of samples) power += sample * sample;
  return power > samples.length * Math.max(0.009, background * 2) ** 2;
}
