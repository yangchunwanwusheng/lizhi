import { ref, shallowRef, onBeforeUnmount } from 'vue';
import { tokenKey } from '../api';

export function useCall(
  path: string,
  input: (text: string) => void,
  finish: () => void,
  onClip: (blob: Blob, seconds: number, turn: number) => void,
  incomplete?: (text: string) => void,
) {
  const mic = ref(false),
    camera = shallowRef<MediaStream>(),
    muted = ref(false),
    level = ref(0);
  const partial = ref(''),
    notice = ref(''),
    phase = ref(''),
    auto = ref(true),
    talking = ref(false),
    recording = ref(false);
  let device: MediaStream | undefined,
    ctx: AudioContext | undefined,
    output: AudioContext | undefined,
    ws: WebSocket | undefined,
    work: AudioWorkletNode | undefined;
  let generation = 0,
    playback: AbortController | undefined,
    rec: MediaRecorder | undefined;
  let channel: string | undefined;
  let analyser: AnalyserNode | undefined;
  const frequencies = new Uint8Array(128);
  function bands() {
    if (!analyser) return;
    analyser.getByteFrequencyData(frequencies);
    return frequencies;
  }
  const sources = new Set<AudioBufferSourceNode>();
  const segments = new Map<string, { text: string; complete: boolean }>();
  const consumed = new Set<string>();
  let releaseConnect: ((value: boolean) => void) | undefined;
  function discardSegments() {
    for (const id of segments.keys()) consumed.add(id);
    segments.clear();
    partial.value = '';
  }
  function interruptCapture() {
    const fragment = partial.value;
    stop();
    if (fragment) (incomplete || input)(fragment);
  }
  function takePartial() {
    const saved = partial.value;
    discardSegments();
    if (saved) input(saved);
  }
  let pending = 0,
    quiet = 0,
    timeout = 0,
    barge = 0,
    hold = false,
    finalWord = '',
    lastVoice = 0;
  const traceKey = 'lz.trace.' + path.split('/').at(-1);
  let trace: { event: string; ms: number }[] = [];
  try {
    trace = JSON.parse(sessionStorage.getItem(traceKey) || '[]');
  } catch {
    /* 使用新时序 */
  }
  if (!Array.isArray(trace)) trace = [];
  function mark(event: string, ms = Date.now()) {
    trace.push({ event, ms });
    if (trace.length > 2400) trace.shift();
    try {
      sessionStorage.setItem(traceKey, JSON.stringify(trace));
    } catch {
      /* 仍可在通话中导出 */
    }
  }
  function download() {
    const url = URL.createObjectURL(new Blob([JSON.stringify(trace)], { type: 'application/json' }));
    const a = document.createElement('a');
    a.href = url;
    a.download = '砺知-连接时序.json';
    a.click();
    URL.revokeObjectURL(url);
  }
  function cancel() {
    playback?.abort();
    playback = undefined;
    for (const source of sources) source.stop();
    sources.clear();
    talking.value = false;
  }
  function disarm() {
    clearTimeout(pending);
    clearTimeout(quiet);
    finalWord = '';
  }
  function prepareVoice() {
    if (mic.value && ws?.readyState === WebSocket.OPEN && ws.bufferedAmount < 96000) {
      ws.send('prepare_voice');
      mark('tts_warmup');
    }
  }
  function interrupt() {
    if (talking.value) mark('interrupt');
    cancel();
    phase.value = '';
  }
  function arm(started = performance.now()) {
    clearTimeout(pending);
    if (!auto.value || hold || muted.value || !finalWord || partial.value || segments.size) return;
    const thinking =
      /(我想想|我想一下|等一下|稍等|让我想|嗯+|呃+|然后|因为|比如|第一点|接下来|我的意思是|那个|还有|就是说)[。，、！？…\s]*$/.test(
        finalWord,
      );
    if (thinking) {
      phase.value = '可以继续说，或点「说完了」';
      return;
    }
    phase.value = '等你说完';
    pending = window.setTimeout(
      () => {
        if (hold || muted.value || !mic.value || partial.value || segments.size || !finalWord || !auto.value) return;
        // 只有新转写能持续阻止交卷。背景声可以短暂延长等待，不能一直占着话轮。
        if (performance.now() - lastVoice < 540 && performance.now() - started < 1750) {
          arm(started);
          return;
        }
        disarm();
        if (lastVoice) mark('voice_last_energy', Math.round(Date.now() - (performance.now() - lastVoice)));
        mark('auto_submit');
        finish();
      },
      /[，、：；,;:]$/.test(finalWord)
        ? 920
        : lastVoice
          ? Math.min(500, Math.max(180, 930 - (performance.now() - lastVoice)))
          : 430,
    );
  }
  function mute() {
    if (!muted.value) takePartial();
    muted.value = !muted.value;
    if (device) for (const t of device.getAudioTracks()) t.enabled = !muted.value;
    disarm();
    phase.value = muted.value ? '麦克风已关闭' : '';
  }
  function block(value: boolean) {
    hold = value;
    disarm();
    discardSegments();
    interrupt();
    if (value) endClip();
  }
  function endClip() {
    if (rec?.state === 'recording') rec.stop();
    recording.value = false;
    rec = undefined;
  }
  function startClip(turn: number) {
    if (!device || rec || !camera.value) return;
    if (typeof MediaRecorder === 'undefined') {
      notice.value = '浏览器不支持录制，仍可使用视频预览和语音问答。';
      return;
    }
    try {
      const recorder = new MediaRecorder(device, { videoBitsPerSecond: 850000 });
      const parts: Blob[] = [];
      recorder.ondataavailable = (e) => {
        if (e.data.size) parts.push(e.data);
      };
      let started = performance.now();
      recorder.onstart = () => {
        // 此事件晚于start()调用。旧片段的迟到通知不能点亮下一问的录制指示。
        if (rec !== recorder) return;
        started = performance.now();
        recording.value = true;
        mark('clip_started');
      };
      // MediaRecorder的完成事件可能晚于下一问。片段始终归到启动录制时的那一问。
      recorder.onstop = () => {
        if (parts.length) {
          onClip(
            new Blob(parts, { type: recorder.mimeType }),
            Math.round((performance.now() - started) / 1000),
            turn,
          );
        } else {
          mark('clip_empty');
        }
      };
      recorder.onerror = () => {
        if (rec !== recorder) return;
        recording.value = false;
        rec = undefined;
        notice.value = '本段录像未完成，面试和已保存的回答不受影响。';
        mark('clip_error');
      };
      recorder.start(3000);
      rec = recorder;
    } catch {
      notice.value = '当前设备无法录制，可继续面试。';
    }
  }
  function stopVideo() {
    endClip();
    if (camera.value) for (const track of camera.value.getVideoTracks()) track.stop();
    camera.value = undefined;
  }
  function stop() {
    generation++;
    releaseConnect?.(false);
    releaseConnect = undefined;
    discardSegments();
    consumed.clear();
    channel = undefined;
    lastVoice = 0;
    barge = 0;
    endClip();
    disarm();
    interrupt();
    clearTimeout(timeout);
    if (ws) {
      ws.onclose = null;
      ws.onmessage = null;
      ws.close();
      ws = undefined;
    }
    if (work) {
      work.port.onmessage = null;
      work.disconnect();
      work = undefined;
    }
    device?.getTracks().forEach((t) => t.stop());
    device = undefined;
    camera.value = undefined;
    void ctx?.close();
    analyser?.disconnect();
    analyser = undefined;
    void output?.close();
    output = undefined;
    ctx = undefined;
    level.value = 0;
    partial.value = '';
    mic.value = false;
    muted.value = false;
    hold = false;
  }
  function noAudio() {
    clearTimeout(quiet);
    quiet = window.setTimeout(() => {
      if (!hold && !talking.value && mic.value && !muted.value) {
        if (segments.size && !partial.value) {
          discardSegments();
          if (finalWord) {
            arm();
            return;
          }
        }
        phase.value = partial.value ? '还在等待转写，可点修正继续' : '想好再说，我在听';
      }
    }, 8500);
  }
  async function start(video: boolean, reviewTurnId?: string) {
    stop();
    notice.value = '';
    phase.value = '正在连接';
    const g = generation;
    try {
      const context = (ctx = new AudioContext({ sampleRate: 16000 }));
      // 录音按听写接口的采样率送出，24kHz播报直接送到设备原生采样率的输出。
      if (!reviewTurnId) output = new AudioContext({ latencyHint: 'interactive' });
      await Promise.all([context.resume(), output?.resume()]);
      if (g !== generation) return false;
      await context.audioWorklet.addModule('/mic-stream.js');
      if (g !== generation) return false;
      const audio = { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true };
      let stream: MediaStream;
      try {
        stream = await navigator.mediaDevices.getUserMedia({
          audio,
          video: video ? { width: { ideal: 1280 }, height: { ideal: 720 } } : false,
        });
      } catch (e) {
        if (!video || g !== generation) throw e;
        stream = await navigator.mediaDevices.getUserMedia({ audio });
        notice.value = '摄像头不可用，已仅连接麦克风。';
      }
      if (g !== generation) {
        stream.getTracks().forEach((t) => t.stop());
        return false;
      }
      device = stream;
      if (stream.getVideoTracks().length) camera.value = stream;
      const socket = (ws = new WebSocket(location.origin.replace(/^http/, 'ws') + path + '/listen'));
      const node = (work = new AudioWorkletNode(context, 'lizhi-mic'));
      context.createMediaStreamSource(stream).connect(node);
      const gain = context.createGain();
      gain.gain.value = 0;
      node.connect(gain).connect(context.destination);
      node.port.onmessage = ({ data }) => {
        if (socket.readyState !== 1 || !mic.value || g !== generation) return;
        if (socket.bufferedAmount > 96000) {
          interruptCapture();
          notice.value = '网络积压，已停止收音。请重连或用文字继续。';
          return;
        }
        level.value = Math.min(1, data.rms * 9);
        const active = data.rms > 0.018 && !hold && !muted.value;
        if (active) {
          lastVoice = performance.now();
          if (talking.value && ++barge >= 3) {
            interrupt();
            barge = 0;
          }
        } else barge = 0;
        socket.send(hold || muted.value ? new ArrayBuffer(data.pcm.byteLength) : data.pcm);
      };
      return await new Promise<boolean>((resolve) => {
        releaseConnect = resolve;
        const fail = () => {
          if (g === generation) {
            mark('connection_lost');
            interruptCapture();
            notice.value = '连接已断开，草稿已保留。请重新连接或切换文字。';
          }
          resolve(false);
        };
        timeout = window.setTimeout(fail, 15000);
        socket.onopen = () =>
          socket.send(
            JSON.stringify({ token: localStorage.getItem(tokenKey), consent: true, review_turn_id: reviewTurnId }),
          );
        socket.onclose = fail;
        stream.getAudioTracks()[0].onended = fail;
        socket.onmessage = (e) => {
          if (g !== generation) return;
          const msg = JSON.parse(e.data);
          if (msg.type === 'ready') {
            releaseConnect = undefined;
            channel = msg.channel;
            clearTimeout(timeout);
            mic.value = true;
            phase.value = '';
            mark('asr_ready');
            noAudio();
            resolve(true);
            return;
          }
          const id = msg.id || 'inflight';
          if (hold || muted.value) {
            if (msg.id) consumed.add(id);
            return;
          }
          if (msg.id && consumed.has(id)) return;
          if (msg.type === 'start') {
            clearTimeout(pending);
            noAudio();
            if (!segments.has(id)) segments.set(id, { text: '', complete: false });
            mark('voice_detected');
            return;
          }
          if (msg.type === 'end') {
            mark('voice_stopped');
            return;
          }
          if (msg.type !== 'partial' && msg.type !== 'final') return;
          const text = msg.text?.trim() || '';
          noAudio();
          clearTimeout(pending);
          const acknowledgement = talking.value && /^(嗯+|哦|对|好)[，。！？]*$/.test(text);
          if (text && !acknowledgement && talking.value) interrupt();
          if (msg.type === 'partial' && !partial.value && text) mark('transcript_first');
          segments.set(id, { text: acknowledgement ? '' : text, complete: msg.type === 'final' });
          for (const [key, part] of segments) {
            if (!part.complete) break;
            segments.delete(key);
            if (key !== 'inflight') consumed.add(key);
            if (part.text) {
              mark('transcript_final');
              input(part.text);
              finalWord = part.text;
            }
          }
          partial.value = Array.from(segments.values())
            .map((v) => v.text)
            .join('');
          if (!talking.value) phase.value = partial.value ? '正在转写' : '';
          if (!segments.size) arm();
        };
      });
    } catch {
      if (g === generation) {
        stop();
        notice.value = '麦克风未连接。请检查浏览器权限和设备，或用文字继续。';
      }
      return false;
    }
  }
  async function speak(text: string, role: string) {
    const context = output;
    if (!context || !mic.value || hold || !text) return;
    cancel();
    disarm();
    if (notice.value.startsWith('播报未完成')) notice.value = '';
    mark('tts_start');
    const request = (playback = new AbortController());
    const timer = window.setTimeout(() => request.abort('timeout'), 8500);
    let first = true,
      audible = false,
      at = 0;
    talking.value = true;
    phase.value = '准备播报';
    try {
      const response = await fetch(path + '/say', {
        method: 'POST',
        body: JSON.stringify({ text, role, channel, continuous: true, buffered: true }),
        signal: request.signal,
        headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + localStorage.getItem(tokenKey) },
      });
      if (!response.ok || !response.body) throw Error();
      mark('tts_headers');
      const enqueue = (buf: AudioBuffer) => {
        if (request.signal.aborted || playback !== request || context.state === 'closed') return;
        const channel = buf.getChannelData(0);
        const node = context.createBufferSource();
        node.buffer = buf;
        if (!analyser) {
          analyser = context.createAnalyser();
          analyser.fftSize = 256;
          analyser.smoothingTimeConstant = 0.64;
          analyser.connect(context.destination);
        }
        node.connect(analyser);
        sources.add(node);
        node.onended = () => sources.delete(node);
        if (at && context.currentTime - at > 0.1) mark('tts_gap');
        at = Math.max(at, context.currentTime + 0.025);
        node.start(at);
        if (!audible) {
          const onset = channel.findIndex((value) => Math.abs(value) > 0.002);
          if (onset >= 0) {
            audible = true;
            mark(
              'tts_scheduled',
              Math.round(Date.now() + 1000 * (at - context.currentTime + onset / buf.sampleRate)),
            );
          }
        }
        at += buf.duration;
        if (first) {
          first = false;
          clearTimeout(timer);
          mark('tts_first');
          phase.value = '面试官正在说话';
        }
      };
      if (response.headers.get('content-type')?.includes('audio/mpeg')) {
        const data = await response.arrayBuffer();
        if (request.signal.aborted) return;
        enqueue(await context.decodeAudioData(data));
      } else {
        // 兼容仍在返回PCM的后端。切换场次或打断后，异步到达的数据不得再出声。
        const reader = response.body.getReader();
        let tail: number | undefined;
        while (true) {
          const { done, value } = await reader.read();
          if (done || request.signal.aborted) break;
          const bytes = tail === undefined ? value : Uint8Array.from([tail, ...value]);
          tail = bytes.length % 2 ? bytes.at(-1) : undefined;
          const data = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
          const n = bytes.length >> 1;
          if (!n) continue;
          const buf = context.createBuffer(1, n, 24000),
            channel = buf.getChannelData(0);
          for (let i = 0; i < n; i++) channel[i] = data.getInt16(i * 2, true) / 32768;
          enqueue(buf);
        }
      }
      if (first) throw Error();
      await new Promise((r) => setTimeout(r, Math.max(0, (at - context.currentTime) * 1000)));
    } catch {
      if (request === playback && (!request.signal.aborted || request.signal.reason === 'timeout')) {
        mark('tts_unavailable');
        notice.value = '播报未完成，可看文字继续或重听。';
      }
    } finally {
      clearTimeout(timer);
      if (request === playback) {
        talking.value = false;
        phase.value = '';
        noAudio();
        mark('tts_end');
      }
    }
  }
  onBeforeUnmount(stop);
  return {
    mic,
    camera,
    muted,
    phase,
    partial,
    level,
    bands,
    notice,
    auto,
    talking,
    recording,
    start,
    stop,
    stopVideo,
    prepareVoice,
    takePartial,
    speak,
    mute,
    interrupt,
    block,
    mark,
    download,
    startClip,
    endClip,
    disarm,
  };
}
