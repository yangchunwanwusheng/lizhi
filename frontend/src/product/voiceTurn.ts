import { isAcknowledgement } from '../voiceFloor';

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
    const segment = previous ?? { text: '', complete: false, overlap: playing, begin };
    this.segments.set(id, segment);
    if (msg.type === 'start' || msg.type === 'end') return { signal: true } as const;

    const text = msg.text?.trim() || '';
    const ack = segment.overlap && isAcknowledgement(text);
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
    return { signal: false, ack, text, committed, partial } as const;
  }
}
