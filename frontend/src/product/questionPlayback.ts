import type { PlaybackTrace } from '../voiceFloor';

type Mark = (event: string, ms?: number) => void;

// 一次请求对应一条完整题面。网络读完和所有音频节点自然结束缺一不可。
export class QuestionPlayback {
  private started?: number;
  private request = new AbortController();
  private sources = new Set<AudioBufferSourceNode>();
  private gain: GainNode;
  private drained?: () => void;
  private at = 0;
  private audible = false;
  private observations: Partial<PlaybackTrace> = {};
  private timer = 0;

  private readonly context: AudioContext;
  private readonly chars: number;
  private readonly mark: Mark;
  private readonly onFirst: () => void;
  readonly purpose: 'question' | 'wait';

  constructor(
    context: AudioContext,
    destination: AudioNode,
    chars: number,
    mark: Mark,
    onFirst: () => void,
    purpose: 'question' | 'wait' = 'question',
  ) {
    this.context = context;
    this.chars = chars;
    this.mark = mark;
    this.onFirst = onFirst;
    this.purpose = purpose;
    this.gain = context.createGain();
    this.gain.connect(destination);
  }

  private elapsed() {
    // 合成等待、输出挂起、末帧之后的网络等待都不属于播放进度。
    if (this.started === undefined) return 0;
    return Math.max(0, Math.round(1000 * (Math.min(this.context.currentTime, this.at) - this.started)));
  }

  signal() {
    this.observations.first_signal_ms ??= this.elapsed();
    this.duck();
  }

  private duck() {
    const now = this.context.currentTime;
    const volume = this.gain.gain;
    volume.cancelScheduledValues(now);
    volume.setTargetAtTime(0.25, now, 0.025);
    volume.setTargetAtTime(1, now + 0.28, 0.07);
  }

  transcript(ack: boolean) {
    this.observations.first_text_ms ??= this.elapsed();
    if (ack) {
      this.observations.first_ack_ms ??= this.elapsed();
      const now = this.context.currentTime;
      this.gain.gain.cancelScheduledValues(now);
      this.gain.gain.setTargetAtTime(1, now, 0.07);
    } else this.duck();
  }

  stop(outcome: PlaybackTrace['outcome']) {
    clearTimeout(this.timer);
    this.request.abort();
    for (const source of this.sources) source.stop();
    this.sources.clear();
    this.drained?.();
    this.gain.disconnect();
    return {
      ...this.observations,
      outcome,
      end_ms: this.elapsed(),
      completed_chars: outcome === 'ended' && this.audible ? this.chars : 0,
    };
  }

  async play(load: (signal: AbortSignal) => Promise<Response>, completePCM?: (pcm: Uint8Array) => void, cached = false) {
    const signal = this.request.signal;
    this.timer = window.setTimeout(() => this.request.abort(), 8500);
    const response = await load(signal);
    signal.throwIfAborted();
    if (!response.ok || !response.body) {
      this.mark(response.status === 429 ? 'tts_rate_limited' : response.status >= 500 ? 'tts_service_error' : 'tts_response_error');
      throw Error(response.status === 429 ? 'tts_rate_limited' : 'tts_response');
    }
    this.mark(cached ? 'tts_cache_hit' : 'tts_headers');
    if (response.headers.get('content-type')?.includes('audio/mpeg')) {
      const data = await response.arrayBuffer();
      signal.throwIfAborted();
      this.enqueue(await this.context.decodeAudioData(data));
    } else {
      const pcm = await this.readPCM(response.body, !!completePCM);
      signal.throwIfAborted();
      if (pcm && this.audible) completePCM?.(pcm);
    }
    signal.throwIfAborted();
    if (!this.at) throw Error('tts_empty');
    // AudioContext挂起时墙钟仍在走，必须等到实际输出节点的ended事件。
    if (this.sources.size) await new Promise<void>((resolve) => (this.drained = resolve));
    signal.throwIfAborted();
  }

  private async readPCM(body: ReadableStream<Uint8Array>, retain: boolean) {
    const reader = body.getReader();
    // 仅保留一题最多约41秒PCM；超限仍正常流式播放，不缓存。
    const limit = 2_000_000;
    let parts: Uint8Array[] | undefined = retain ? [] : undefined;
    let total = 0;
    let tail: number | undefined;
    while (true) {
      const { value, done } = await reader.read();
      this.request.signal.throwIfAborted();
      if (done) break;
      total += value.length;
      if (parts) {
        if (total <= limit) parts.push(value.slice());
        else parts = undefined;
      }
      const bytes = tail === undefined ? value : Uint8Array.from([tail, ...value]);
      tail = bytes.length % 2 ? bytes.at(-1) : undefined;
      const data = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
      const n = bytes.length >> 1;
      if (!n) continue;
      const buf = this.context.createBuffer(1, n, 24000);
      const channel = buf.getChannelData(0);
      for (let i = 0; i < n; i++) channel[i] = data.getInt16(i * 2, true) / 32768;
      this.enqueue(buf);
    }
    if (tail !== undefined) throw Error('tts_incomplete_sample');
    // 24kHz单声道16位的20ms仅为格式下限，不推断文字已听长度或语义完整性。
    if (total > 0 && total < 960) throw Error('tts_incomplete_audio');
    if (!parts || !total) return;
    const pcm = new Uint8Array(total);
    let offset = 0;
    for (const part of parts) {
      pcm.set(part, offset);
      offset += part.length;
    }
    return pcm;
  }

  private enqueue(buf: AudioBuffer) {
    this.request.signal.throwIfAborted();
    const context = this.context;
    const node = context.createBufferSource();
    node.buffer = buf;
    node.connect(this.gain);
    this.sources.add(node);
    node.onended = () => {
      this.sources.delete(node);
      if (!this.sources.size) this.drained?.();
    };
    const first = !this.at;
    if (this.at && context.currentTime - this.at > 0.1) this.mark('tts_gap');
    this.at = Math.max(this.at, context.currentTime + 0.025);
    node.start(this.at);
    this.started ??= this.at;
    if (!this.audible) {
      const onset = buf.getChannelData(0).findIndex((value) => Math.abs(value) > 0.002);
      if (onset >= 0) {
        this.audible = true;
        this.mark('tts_scheduled', Math.round(Date.now() + 1000 * (this.at - context.currentTime + onset / buf.sampleRate)));
      }
    }
    this.at += buf.duration;
    if (first) {
      clearTimeout(this.timer);
      this.mark('tts_first');
      this.onFirst();
    }
  }
}
