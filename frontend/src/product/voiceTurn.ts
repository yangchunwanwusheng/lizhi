import { isAcknowledgement, VoiceFloor } from '../voiceFloor.ts';

export type Recognition = {
  type: 'start' | 'end' | 'partial' | 'final';
  id?: string;
  text?: string;
  begin?: number;
};

type Segment = {
  text: string;
  complete: boolean;
  overlap: boolean;
  floor: VoiceFloor;
  begin?: number;
};

// 一个听写连接内，先开始的片段先交给草稿。已确认的结果不能再被局部假设覆盖。
export class VoiceTurn {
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
    const segment = previous ?? { text: '', complete: false, overlap: playing, floor: new VoiceFloor(), begin };
    this.segments.set(id, segment);
    if (msg.type === 'start' || msg.type === 'end') return { signal: true } as const;

    const text = msg.text?.trim() || '';
    const ack = segment.overlap && isAcknowledgement(text);
    // 短暂的中间结果可能继续长成附和。复用现有接话判断，终稿保留所有非附和原话。
    const interrupt = !!text && (msg.type === 'final' ? !ack : segment.floor.text(text));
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
      if (item.text) committed.push(item.text);
    }
    return { signal: false, ack, text, interrupt, committed, partial } as const;
  }
}

// 最终转写只表示当前识别片段闭合。音量能推迟交卷，不能作为交卷依据。
export function submissionDelay(text: string, started: number, now: number, signal: number, voice: number) {
  const thinking =
    /(我想想|我想一下|等一下|稍等|让我想|嗯+|呃+|然后|因为|比如|第一点|接下来|我的意思是|那个|还有|就是说)[。，、！？…\s]*$/.test(
      text,
    );
  if (thinking || /(?:…|\.{3})[。！？\s]*$/.test(text)) return null;
  const pause = /[。！？.!?]$/.test(text) ? 1250 : 2300;
  const due = Math.max(started + pause, signal + 240, voice + 1100);
  if (due > now && now - started >= 3200) return null;
  return Math.max(0, Math.ceil(due - now));
}
