import { compactSpeech, isAcknowledgement, VoiceFloor } from '../voiceFloor.ts';

export type Recognition = {
  type: 'start' | 'end' | 'partial' | 'final';
  id?: string;
  text?: string;
  begin?: number;
};

type Segment = {
  text: string;
  complete: boolean;
  revisedShort: boolean;
  overlap: boolean;
  floor: VoiceFloor;
  begin?: number;
};

// 一个听写连接内，先开始的片段先交给草稿。已确认的结果不能再被局部假设覆盖。
export class VoiceTurn {
  revisedShort = false;
  private segments = new Map<string, Segment>();
  private consumed = new Set<string>();
  private boundary = 0;
  private sentMs = 0;

  get waiting() {
    return this.segments.size > 0;
  }

  frame(bytes: number) {
    // 与上行的16kHz单声道PCM共用时钟，包括静音帧。
    this.sentMs += bytes / 32;
  }

  discard() {
    for (const id of this.segments.keys()) this.consumed.add(id);
    this.segments.clear();
    this.revisedShort = false;
    this.boundary = this.sentMs;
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
      overlap: playing,
      floor: new VoiceFloor(),
      begin,
    };
    this.segments.set(id, segment);
    if (msg.type === 'start' || msg.type === 'end') return { signal: true } as const;

    const text = msg.text?.trim() || '';
    const ack = segment.overlap && isAcknowledgement(text);
    // 短暂的中间结果可能继续长成附和。复用现有接话判断，终稿保留所有非附和原话。
    const interrupt = !!text && (msg.type === 'final' ? !ack : segment.floor.text(text));
    // 极短的思考声有时会被终稿改成完整短句。仅延长停顿，不用中间假设替换原话。
    if (msg.type === 'final' && segment.text) {
      const interim = compactSpeech(segment.text);
      const final = compactSpeech(text);
      segment.revisedShort =
        interim.length >= 2 && final.length <= 6 && !/[？?]$/.test(text) && !final.startsWith(interim);
    }
    segment.text = ack ? '' : text;
    segment.complete = msg.type === 'final';
    segment.begin ??= begin;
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
        this.revisedShort = item.revisedShort;
      }
    }
    return { signal: false, ack, text, interrupt, committed, partial } as const;
  }
}

// 最终转写只表示当前识别片段闭合。音量能推迟交卷，不能作为交卷依据。
export function submissionDelay(
  text: string,
  started: number,
  now: number,
  signal: number,
  voice: number,
  revisedShort = false,
) {
  const thinking =
    /(我想想|我想一下|等一下|稍等|让我想|嗯+|呃+|然后|因为|比如|第一点|接下来|我的意思是|那个|还有|就是说)[。，、！？…\s]*$/.test(
      text,
    );
  // 听写会给引子补句号。只看末尾尚未展开的部分，避免上一句阻止后续的完整答案提交。
  const tail = text.replace(/[，。！、：,.:!\s]+$/, '').split(/[，。.!！,、]/).at(-1)!.trim();
  const outline =
    /分[一二两三四五几1-5]个?(?:点|方面|部分|步骤)来?(?:说|讲|回答)$/.test(tail) ||
    /^第[一二三四五1-5](?:点|步)?$/.test(tail);
  const adding = /^(?:我[想来]?)?[再先]?(?:补充|解释|说明|展开|说|讲)一下$/.test(tail);
  if (thinking || outline || adding || /(?:…|\.{3})[。！？\s]*$/.test(text)) return null;

  // 简短的开场提示也可能独立成句，给一次额外停顿，仍允许自然交卷。
  const intro = /^(?:我[想来]?)?先(?:说|讲|谈|介绍|解释|说明)一下[^？?]{1,10}$/.test(tail);
  const complete = /[。！？.!?]$/.test(text);
  let pause = intro || revisedShort ? 2800 : complete ? 1250 : 2300;
  // 终稿到达前，麦克风已连续送出一段静音。只给有近期连续人声的完整句计入这段等待。
  // 至少留250ms接下一口气，后来出现的音量仍能推迟提交，旧片段和单帧噪声不能加速。
  if (complete && !intro && !revisedShort && voice > 0 && started - voice <= 2400 && signal <= started) {
    pause -= Math.min(1000, started - signal);
  }
  const due = Math.max(started + pause, signal + 240, voice + 1100);
  if (due > now && now - started >= 3200) return null;
  return Math.max(0, Math.ceil(due - now));
}
