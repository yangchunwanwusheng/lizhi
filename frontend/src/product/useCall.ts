import { ref, shallowRef, onBeforeUnmount, watch } from 'vue';
import { tokenKey } from '../api';
import type { PlaybackTrace } from '../voiceFloor';
import { QuestionPlayback } from './questionPlayback';
import { VoiceTurn, preparationDelay, resumedSpeech, submissionPlan } from './voiceTurn';

export function useCall(
  path: string,
  input: (text: string) => void,
  finish: () => void,
  onClip: (blob: Blob, seconds: number, submissionId: string) => void,
  incomplete?: (text: string) => void,
  speculative?: { stable: () => void; invalidate: () => void; holding: () => boolean },
  delivery?: { audio: (pcm: ArrayBuffer, rate: number) => void; transcript: (text: string) => void; pause: () => void },
) {
  const mic = ref(false),
    camera = shallowRef<MediaStream>(),
    muted = ref(false),
    level = ref(0);
  const partial = ref(''),
    notice = ref(''),
    phase = ref(''),
    auto = ref(true),
    longPause = ref(false),
    talking = ref(false),
    recording = ref(false);
  let device: MediaStream | undefined,
    ctx: AudioContext | undefined,
    output: AudioContext | undefined,
    ws: WebSocket | undefined,
    work: AudioWorkletNode | undefined;
  let generation = 0,
    playback: QuestionPlayback | undefined,
    rec: MediaRecorder | undefined;
  // 仅当前话轮的一条完整面试官PCM，不保存麦克风或跨场数据。
  let replay: { question: string; role: string; pcm: ArrayBuffer } | undefined;
  let channel: string | undefined;
  let analyser: AnalyserNode | undefined;
  let microphoneTail: AnalyserNode | undefined;
  const recentSamples = new Float32Array(512);
  let background = 0;
  const frequencies = new Uint8Array(128);
  function bands() {
    if (!analyser) return;
    analyser.getByteFrequencyData(frequencies);
    return frequencies;
  }
  let turn = new VoiceTurn();
  const traces: PlaybackTrace[] = [];
  let releaseConnect: ((value: boolean) => void) | undefined;
  // 停顿时先应一声“嗯”，不抢话权：麦克风照常收，接着说就作废重来。
  const ACKS = ['嗯。', '嗯，好。'];
  let ackClips: AudioBuffer[] = [], ackRole = '', ackUntil = 0, ackAt = -Infinity, ackTurn = 0;
  async function loadAcks(role: string) {
    const context = output;
    if (!context || ackRole === role) return;
    ackRole = role;
    ackClips = [];
    for (const text of ACKS) {
      try {
        const response = await fetch(path + '/say', {
          method: 'POST',
          body: JSON.stringify({ text, role, continuous: true, buffered: true }),
          headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + localStorage.getItem(tokenKey) },
        });
        if (!response.ok) return;
        const pcm = new DataView(await response.arrayBuffer());
        const clip = context.createBuffer(1, Math.max(1, pcm.byteLength >> 1), 24000);
        const data = clip.getChannelData(0);
        for (let i = 0; i < pcm.byteLength >> 1; i++) data[i] = pcm.getInt16(i * 2, true) / 32768;
        if (role === ackRole) ackClips.push(clip);
      } catch {
        return; // 应声缺席不影响问答。
      }
    }
  }
  function acknowledge() {
    const context = output;
    const now = performance.now();
    if (!context || !mic.value || !ackClips.length || now - ackAt < 6000 || talking.value) return;
    const source = context.createBufferSource();
    source.buffer = ackClips[ackTurn++ % ackClips.length];
    source.connect(context.destination);
    source.start();
    ackAt = now;
    ackUntil = now + source.buffer.duration * 1000 + 300;
    mark('ack_scheduled');
  }
  function discardSegments() {
    turn.discard();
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
    prepareTimer = 0,
    quiet = 0,
    timeout = 0,
    activeFrames = 0,
    hold = false,
    lingering = false,
    finalWord = '',
    armedAt = 0,
    voiceAfterFinal = false,
    lastSignal = 0,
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
  function closePlayback(outcome: PlaybackTrace['outcome']) {
    if (!playback) return;
    const trace = playback.stop(outcome);
    // 确认等候不是播报原题，不能误报为候选人只听到了题面的几个字。
    if (playback.purpose === 'question') {
      traces.push(trace);
      if (traces.length > 6) traces.shift();
    }
    playback = undefined;
    talking.value = false;
    phase.value = '';
  }
  function changeTurn(keepReplay = false) {
    if (!keepReplay) replay = undefined;
    interrupt();
    disarm();
    discardSegments();
    // 暂停、恢复或其他仅增加revision的操作仍属于同一题；此前的打断和已听进度不能丢失。
    if (!keepReplay) traces.length = 0;
    activeFrames = lastSignal = lastVoice = 0;
    phase.value = '';
  }
  function answerPlayback() {
    interrupt();
    return traces.length ? traces.slice() : undefined;
  }
  function playbackSnapshot() {
    return traces.length ? traces.slice() : undefined;
  }
  function playbackSubmitted() {
    traces.length = 0;
  }
  function invalidatePreparation() {
    clearTimeout(prepareTimer);
    prepareTimer = 0;
    speculative?.invalidate();
  }
  function disarm(invalidate = true) {
    clearTimeout(pending);
    clearTimeout(quiet);
    if (invalidate) invalidatePreparation();
    else clearTimeout(prepareTimer);
    finalWord = '';
    // 转写区可能已经换掉，收不到移开事件。
    lingering = false;
  }
  // 人正在看转写或准备点修正时不交卷；移开后从头计时。
  function linger(value: boolean) {
    if (lingering === value) return;
    lingering = value;
    clearTimeout(pending);
    if (!value) arm();
    else if (finalWord && auto.value) phase.value = '在看转写，先不交';
  }
  function prepareVoice() {
    if (mic.value && ws?.readyState === WebSocket.OPEN && ws.bufferedAmount < 96000) {
      ws.send('prepare_voice');
      mark('tts_warmup');
    }
  }
  function interrupt() {
    if (talking.value) mark('interrupt');
    closePlayback('cancelled');
  }
  function hasRecentSpeech() {
    if (!microphoneTail) return false;
    microphoneTail.getFloatTimeDomainData(recentSamples);
    return resumedSpeech(recentSamples, background);
  }
  function schedulePreparation() {
    if (prepareTimer || !speculative || !mic.value || !auto.value || hold || muted.value ||
        talking.value || !finalWord || voiceAfterFinal || turn.waiting) return;
    const plan = submissionPlan(finalWord, armedAt, performance.now(), lastSignal, lastVoice,
      turn.revisedShort, turn.replyRequested, longPause.value);
    if (!plan.preparable || plan.delay === null || plan.delay <= 0) return;
    // 转写期间已观察到的静默只抵扣预备等待，自动提交仍由arm独立决定。
    const signal = lastSignal, word = finalWord, g = generation;
    prepareTimer = window.setTimeout(() => {
      prepareTimer = 0;
      if (g === generation && mic.value && auto.value && !hold && !muted.value && !talking.value &&
          !turn.waiting && finalWord === word && lastSignal === signal && !hasRecentSpeech()) speculative.stable();
    }, preparationDelay(performance.now(), signal, longPause.value ? plan.delay : undefined));
  }
  function arm(started = performance.now(), checkedTail = false) {
    clearTimeout(pending);
    if (!mic.value || !auto.value || hold || lingering || muted.value || talking.value || !finalWord || turn.waiting) return;
    armedAt = started;
    const plan = submissionPlan(
      finalWord,
      started,
      performance.now(),
      lastSignal,
      lastVoice,
      turn.revisedShort,
      turn.replyRequested,
      longPause.value,
    );
    const delay = plan.delay;
    if (delay === null) {
      invalidatePreparation();
      phase.value = '可以继续说，或点「说完了」';
      return;
    }
    if (delay) {
      schedulePreparation();
      phase.value = longPause.value && !turn.replyRequested ? '继续听你说，也可以点「说完了」' : '等你说完';
      pending = window.setTimeout(() => arm(started, checkedTail), delay);
      return;
    }
    if (!checkedTail && hasRecentSpeech()) {
      // 等三帧确认新音节。随后沿用正常的能量和转写判断，避免单次噪声无限延长。
      mark('voice_boundary');
      pending = window.setTimeout(() => arm(started, true), 240);
      return;
    }
    acknowledge();
    // 追问已经在提前准备时，多等一会儿不耽误出声，长停顿后接着说也不会被收卷。
    if (speculative?.holding() && !turn.replyRequested) {
      const wait = (lastVoice || started) + 3200 - performance.now();
      if (wait > 0) {
        phase.value = '还想补充就接着说，或点「说完了」';
        pending = window.setTimeout(() => arm(started, true), wait);
        return;
      }
    }
    disarm(false);
    if (lastVoice) mark('voice_last_energy', Math.round(Date.now() - (performance.now() - lastVoice)));
    mark('auto_submit');
    finish();
  }
  watch(longPause, () => {
    if (!finalWord) return;
    clearTimeout(prepareTimer);
    prepareTimer = 0;
    arm();
  }, { flush: 'sync' });
  function mute() {
    delivery?.pause();
    if (!muted.value) takePartial();
    else discardSegments();
    muted.value = !muted.value;
    if (device) for (const t of device.getAudioTracks()) t.enabled = !muted.value;
    disarm();
    phase.value = muted.value ? '麦克风已关闭' : '';
  }
  function block(value: boolean) {
    hold = value;
    if (value) delivery?.pause();
    disarm();
    discardSegments();
    // 进入阻塞时中断旧播报；解除阻塞不能取消恢复连接时刚开始的新播报。
    if (value) interrupt();
    if (value && !muted.value) phase.value = '';
    if (value) endClip();
  }
  function endClip() {
    if (rec?.state === 'recording') rec.stop();
    recording.value = false;
    rec = undefined;
  }
  function startClip(submissionId: string) {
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
            submissionId,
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
  // 只把摄像头接回当前通话，收音和听写不重连。接不上时返回原因。
  async function resumeVideo() {
    const g = generation, current = device;
    if (!current) return '通话已断开';
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 1280 }, height: { ideal: 720 } } });
      if (g !== generation) {
        stream.getTracks().forEach((t) => t.stop());
        return '通话已断开';
      }
      for (const track of current.getVideoTracks()) current.removeTrack(track);
      for (const track of stream.getVideoTracks()) current.addTrack(track);
      camera.value = current;
      return '';
    } catch (e) {
      const name = (e as DOMException).name;
      return name === 'NotAllowedError' ? '浏览器没给摄像头权限'
        : name === 'NotReadableError' ? '摄像头被别的程序占着'
        : name === 'NotFoundError' ? '没找到摄像头' : '摄像头打不开';
    }
  }
  function stop(keepReplay = false) {
    if (!keepReplay) replay = undefined;
    generation++;
    releaseConnect?.(false);
    releaseConnect = undefined;
    discardSegments();
    turn = new VoiceTurn();
    channel = undefined;
    activeFrames = lastSignal = lastVoice = 0;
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
    ackClips = [];
    ackRole = '';
    void ctx?.close();
    analyser?.disconnect();
    analyser = undefined;
    microphoneTail?.disconnect();
    microphoneTail = undefined;
    background = 0;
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
        if (turn.waiting && !partial.value) {
          discardSegments();
          disarm();
          phase.value = '还没收到转写，可重说或手动提交';
          return;
        }
        phase.value = partial.value ? '还在等待转写，可点修正继续' : '想好再说，我在听';
      }
    }, 8500);
  }
  async function start(video: boolean, reviewTurnId?: string) {
    stop(true);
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
      const source = context.createMediaStreamSource(stream);
      source.connect(node);
      microphoneTail = context.createAnalyser();
      microphoneTail.fftSize = recentSamples.length;
      source.connect(microphoneTail);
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
        if (!hold && !muted.value && !talking.value) delivery?.audio(data.pcm, context.sampleRate);
        const active = data.rms > 0.018 && !hold && !muted.value;
        if (active) {
          lastSignal = performance.now();
          if (finalWord) voiceAfterFinal = true;
          invalidatePreparation();
          if (++activeFrames >= 3) lastVoice = lastSignal;
          // 仅凭音量无法区分附和、回声和抢话，先压低播报，等待可用转写。
          playback?.signal();
        } else {
          activeFrames = 0;
          if (!hold && !muted.value) background = 0.8 * background + 0.2 * data.rms;
        }
        socket.send(hold || muted.value ? new ArrayBuffer(data.pcm.byteLength) : data.pcm);
        turn.frame(data.pcm.byteLength);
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
          if (!['start', 'end', 'partial', 'final'].includes(msg.type)) return;
          if (msg.type === 'start' || msg.type === 'partial') {
            if (finalWord) voiceAfterFinal = true;
            invalidatePreparation();
          }
          const result = turn.receive(msg, talking.value || performance.now() < ackUntil, hold || muted.value);
          if (!result) return;
          noAudio();
          clearTimeout(pending);
          if (result.signal) {
            mark(msg.type === 'start' ? 'voice_detected' : 'voice_stopped');
            return;
          }
          if (result.text && playback) {
            playback.transcript(result.ack);
            if (result.interrupt) {
              mark('interrupt');
              closePlayback('words');
            }
          }
          if (msg.type === 'partial' && !partial.value && result.partial) mark('transcript_first');
          for (const text of result.committed) {
            mark('transcript_final');
            if (!hold && !muted.value && !talking.value) delivery?.transcript(text);
            input(text);
            finalWord = text;
            voiceAfterFinal = false;
          }
          partial.value = result.partial;
          if (!talking.value) phase.value = turn.waiting ? '正在转写' : '';
          if (!turn.waiting) arm();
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
  async function speak(question: string, role: string, purpose: 'question' | 'wait' = 'question') {
    const context = output;
    const text = question.replaceAll('`', '').replaceAll('_', ' ');
    if (!context || !mic.value || hold || !text) return;
    if (purpose === 'question' && replay && (replay.question !== question || replay.role !== role)) replay = undefined;
    const saved = purpose === 'question' ? replay : undefined;
    interrupt();
    disarm();
    void loadAcks(role);
    if (notice.value.startsWith('播报未完成')) notice.value = '';
    delivery?.pause();
    mark('tts_start');
    if (!analyser) {
      analyser = context.createAnalyser();
      analyser.fftSize = 256;
      analyser.smoothingTimeConstant = 0.64;
      analyser.connect(context.destination);
    }
    const current = (playback = new QuestionPlayback(context, analyser, [...question].length, mark, () => {
      phase.value = '面试官正在说话';
    }, purpose));
    talking.value = true;
    phase.value = '准备播报';
    try {
      await current.play(
        (signal) =>
          saved
            ? Promise.resolve(new Response(saved.pcm.slice(0), { headers: { 'Content-Type': 'application/octet-stream' } }))
            : fetch(path + '/say', {
                method: 'POST',
                body: JSON.stringify({ text, role, channel, continuous: true, buffered: true }),
                signal,
                headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + localStorage.getItem(tokenKey) },
              }),
        !saved && purpose === 'question'
          ? (pcm) => {
              if (playback === current) replay = { question, role, pcm: pcm.buffer as ArrayBuffer };
            }
          : undefined,
        !!saved,
      );
      if (playback !== current) return;
      closePlayback('ended');
      mark('tts_end');
    } catch (error) {
      if (playback !== current) return;
      closePlayback('error');
      mark('tts_unavailable');
      const reason = error instanceof Error ? error.message : '';
      if (reason === 'tts_rate_limited') {
        notice.value = '播报未完成，语音服务暂时限流。可以继续看文字，稍后再重听。';
      } else if (reason === 'tts_incomplete_audio' || reason === 'tts_incomplete_sample' || reason === 'tts_empty') {
        mark('tts_incomplete');
        replay = undefined;
        notice.value = '播报未完成，收到的音频不完整。可以看文字继续或重听。';
      } else {
        if (error instanceof DOMException && error.name === 'AbortError') mark('tts_timeout');
        else if (error instanceof TypeError) mark('tts_network_error');
        notice.value = '播报未完成，可看文字继续或重听。';
      }
    }
    noAudio();
  }
  onBeforeUnmount(() => stop());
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
    longPause,
    talking,
    recording,
    start,
    stop,
    stopVideo,
    resumeVideo,
    prepareVoice,
    takePartial,
    changeTurn,
    answerPlayback,
    playbackSnapshot,
    playbackSubmitted,
    speak,
    mute,
    interrupt,
    block,
    mark,
    download,
    startClip,
    endClip,
    disarm,
    linger,
    acknowledge,
  };
}
