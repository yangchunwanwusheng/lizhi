import { ref, shallowRef, onBeforeUnmount, watch } from 'vue';
import { tokenKey } from '../api';
import type { PlaybackTrace } from '../voiceFloor';
import { QuestionPlayback } from './questionPlayback';
import { TurnPace, isFiller, type Wait } from './turnPace';
import { VoiceTurn, lastWordAt, preparationDelay, resumedSpeech, submissionPlan, type Recognition } from './voiceTurn';

export function useCall(
  path: string,
  input: (text: string) => void,
  finish: () => void,
  onClip: (blob: Blob, seconds: number, submissionId: string) => void,
  incomplete?: (text: string) => void,
  speculative?: { stable: () => void; invalidate: () => void; holding: () => boolean },
  delivery?: { audio: (pcm: ArrayBuffer, rate: number) => void; transcript: (text: string) => void; pause: () => void },
  // 目前说到哪了，这一问通常至少要讲多少秒。
  said?: () => { answer: string; expected: number },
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
    resumed = ref(false),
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
  const pace = new TurnPace();
  const traces: PlaybackTrace[] = [];
  let releaseConnect: ((value: boolean) => void) | undefined;
  // 交了卷才应一声“嗯”，人还在想的时候不出声。
  const ACKS = ['嗯。', '嗯，好。'];
  let ackClips: AudioBuffer[] = [], ackRole = '', ackUntil = 0, ackAt = -Infinity, ackTurn = 0;
  const requestSpeech = (text: string, role: string, signal?: AbortSignal, to?: string) =>
    fetch(path + '/say', {
      method: 'POST',
      body: JSON.stringify({ text, role, channel: to, continuous: true, buffered: true }),
      signal,
      headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + localStorage.getItem(tokenKey) },
    });
  async function loadAcks(role: string) {
    const context = output;
    if (!context || ackRole === role) return;
    ackRole = role;
    ackClips = [];
    for (const text of ACKS) {
      try {
        const response = await requestSpeech(text, role);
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
  function discardSegments(ago = 0) {
    turn.discard(ago);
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
  // 自动交卷到面试官出声之间。麦克风不关，本人又说起来就先不让面试官开口。
  type Handover = { word: string; quiet: number; earliest: number; noisyFrom: number };
  type Clip = { text: string; role: string; cancel: AbortController; response: Promise<Response>; ready: boolean };
  let handover: Handover | undefined,
    voiced: Clip | undefined,
    replyAt = 0,
    overlapped = false,
    ackTimer = 0;
  let handing = { word: '', quiet: 0, earliest: 0 };
  let pending = 0,
    prepareTimer = 0,
    quiet = 0,
    timeout = 0,
    activeFrames = 0,
    hold = false,
    lingering = false,
    finalWord = '',
    armedAt = 0,
    finalAt = 0,
    endedAt = 0,
    pausedFrom = 0,
    heardAt = 0,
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
    turn.played();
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
    if (!keepReplay) {
      replay = undefined;
      pace.answered();
    }
    interrupt();
    disarm();
    // 上一答说完之后、换题之前刚好又开了口，字还没到，这些话不能丢。
    discardSegments(voiced ? performance.now() - handing.quiet : 0);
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
    if (invalidate) {
      invalidatePreparation();
      pausedFrom = 0;
    } else clearTimeout(prepareTimer);
    finalWord = '';
    // 转写区可能已经换掉，收不到移开事件。
    lingering = false;
  }
  // 人正在看转写或准备点修正时不交卷；移开后从头计时。
  function linger(value: boolean) {
    if (lingering === value) return;
    lingering = value;
    clearTimeout(pending);
    endedAt = 0;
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
  function patience(): Wait {
    // 明确请面试官接话时，不另外等。
    if (turn.replyRequested) return { half: false, speak: 0 };
    const { answer, expected } = said?.() ?? { answer: finalWord, expected: 0 };
    return pace.wait(answer, expected);
  }
  function schedulePreparation() {
    if (prepareTimer || !speculative || !mic.value || !auto.value || hold || muted.value ||
        talking.value || !finalWord || voiceAfterFinal || turn.waiting) return;
    const plan = submissionPlan(finalWord, armedAt, performance.now(), lastSignal, lastVoice,
      turn.revisedShort, turn.replyRequested, longPause.value, 0, endedAt);
    if (!plan.preparable || patience().half || plan.delay === null || plan.delay <= 0) return;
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
    if (!mic.value || !auto.value || hold || lingering || muted.value || talking.value || handover || !finalWord || turn.waiting) return;
    armedAt = started;
    const wait = patience();
    const holding = !turn.replyRequested && !!speculative?.holding();
    const plan = submissionPlan(
      finalWord,
      started,
      performance.now(),
      lastSignal,
      lastVoice,
      turn.revisedShort,
      turn.replyRequested,
      longPause.value,
      // 追问已经在提前准备时，多等一会儿不耽误出声。
      wait.half ? 6000 : holding ? 3200 : 0,
      endedAt,
    );
    const delay = plan.delay;
    if (delay === null) {
      invalidatePreparation();
      phase.value = '可以继续说，或点「说完了」';
      return;
    }
    if (delay) {
      schedulePreparation();
      phase.value = plan.rest ? `没听到新的话，最多再等${Math.ceil(plan.rest / 1000)}秒就当你说完了`
        : wait.half || holding ? '还想补充就接着说，或点「说完了」'
        : longPause.value && !turn.replyRequested ? '继续听你说，也可以点「说完了」' : '等你说完';
      pending = window.setTimeout(() => arm(started, checkedTail), plan.rest ? Math.min(delay, 1000) : delay);
      return;
    }
    if (!checkedTail && hasRecentSpeech()) {
      // 等三帧确认新音节。随后沿用正常的能量和转写判断，避免单次噪声无限延长。
      mark('voice_boundary');
      pending = window.setTimeout(() => arm(started, true), 240);
      return;
    }
    const quiet = lastWordAt(started, lastVoice, endedAt);
    handing = { word: finalWord, quiet, earliest: quiet + wait.speak };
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
  const sounding = () => turn.waiting || activeFrames >= 3 || performance.now() - lastVoice < 400;
  function handOver() {
    const turnover = (handover = { ...handing, noisyFrom: 0 });
    phase.value = '';
    // 停在这里也可能只是在想，过一会儿还没有下文再应声。短答不用等。
    const settle = turnover.earliest > turnover.quiet ? 800 : 0;
    ackTimer = window.setTimeout(() => {
      if (handover === turnover && !resumed.value && !sounding()) acknowledge();
    }, Math.max(settle, turnover.earliest - performance.now()));
  }
  function endHandover() {
    clearTimeout(ackTimer);
    handover = undefined;
    resumed.value = false;
  }
  function dropVoiced() {
    voiced?.cancel.abort();
    voiced = undefined;
  }
  function requestClip(text: string, role: string) {
    const cancel = new AbortController();
    const clip: Clip = { text, role, cancel, response: requestSpeech(text, role, cancel.signal, channel), ready: false };
    const done = () => { clip.ready = true; };
    clip.response.then(done, done);
    return clip;
  }
  /** 新问题定好了，等到可以出声为止。本人又说起来就返回false，这一问先不出。 */
  async function mayReply(question: string, role: string) {
    const turnover = handover;
    if (!turnover) return true;
    clearTimeout(ackTimer);
    let clip: Clip | undefined,
      showBy = 0,
      checkedTail = false;
    while (handover === turnover && !resumed.value) {
      const now = performance.now(), noisy = sounding();
      turnover.noisyFrom = noisy ? turnover.noisyFrom || now : 0;
      let next = 60;
      // 有声音却一直没有字，多半是环境声，最多等3秒。
      if (!noisy || now - turnover.noisyFrom >= 3000) {
        // 声音备好了再换题面，两样一起出来。合成太慢就先出题面。
        if (!clip) {
          clip = requestClip(spokenText(question), role);
          showBy = now + 2500;
        }
        if (now >= Math.max(turnover.earliest, ackUntil) && (clip.ready || now >= showBy)) {
          if (checkedTail || !hasRecentSpeech()) {
            voiced = clip;
            endHandover();
            return true;
          }
          checkedTail = true;
          next = 240;
        }
      }
      await new Promise((resolve) => setTimeout(resolve, next));
    }
    clip?.cancel.abort();
    return !resumed.value;
  }
  /** 这次先不让面试官开口。本人有新的话就接着等他说完。 */
  function release() {
    const again = resumed.value, word = handover?.word || '';
    endHandover();
    if (!again) return;
    // 听到的声音后来没有成句时，也要能再次交卷，不能两边干等。
    finalWord ||= word;
    if (!turn.waiting) arm(finalAt);
  }
  /** 停了一阵又有了新的话，返回开口的时刻。 */
  function spoke(msg: Recognition, text: string, leaked: boolean) {
    const now = performance.now(), ago = leaked ? 300 : turn.since(msg.begin);
    const began = ago === undefined ? heardAt - 300 : now - ago;
    if (pausedFrom && !lingering) pace.resumed(began - pausedFrom, !!handover);
    pausedFrom = 0;
    if (handover) {
      if (isFiller(text)) handover.earliest = Math.max(handover.earliest, now + 2500);
      else {
        resumed.value = true;
        clearTimeout(ackTimer);
      }
    }
    return began;
  }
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
    if (value) {
      endHandover();
      dropVoiced();
      interrupt();
    }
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
    endHandover();
    dropVoiced();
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
          // 应声可能漏进麦克风，不能当成本人又开了口。
          if (++activeFrames >= 3 && !(handover && lastSignal < ackUntil)) lastVoice = lastSignal;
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
          if (!turn.waiting) heardAt = performance.now();
          const result = turn.receive(msg, talking.value || !!handover || performance.now() < ackUntil, hold || muted.value, talking.value);
          if (!result) return;
          noAudio();
          clearTimeout(pending);
          if (result.signal) {
            mark(msg.type === 'start' ? 'voice_detected' : 'voice_stopped');
            return;
          }
          const began = result.interrupt ? spoke(msg, result.text, result.leaked) : 0;
          if (result.text && playback) {
            playback.transcript(result.ack);
            if (result.interrupt) {
              mark('interrupt');
              // 面试官开口不到0.8秒，还听不出在问什么：本人这时说起来，说的还是上一答。
              overlapped = !!replyAt && began < replyAt + 800;
              if (overlapped) {
                pace.resumed(began - handing.quiet, true);
                // 打断了却没有成句，也要能把题再问一遍，不能两边干等。
                finalWord ||= handing.word;
              }
              closePlayback('words');
            }
          }
          if (msg.type === 'partial' && !partial.value && result.partial) mark('transcript_first');
          for (const text of result.committed) {
            mark('transcript_final');
            if (!hold && !muted.value && !talking.value) delivery?.transcript(text);
            input(text);
            finalWord = text;
            finalAt = performance.now();
            const ago = turn.since(turn.ended);
            endedAt = ago === undefined ? 0 : finalAt - ago;
            pausedFrom = lastWordAt(finalAt, lastVoice, endedAt);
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
  const spokenText = (question: string) => question.replaceAll('`', '').replaceAll('_', ' ');
  /** 返回true表示面试官刚开口，本人其实已经接着上一答说了。 */
  async function speak(question: string, role: string, purpose: 'question' | 'wait' = 'question') {
    const context = output;
    const text = spokenText(question);
    const clip = voiced?.text === text && voiced.role === role ? voiced : undefined;
    if (clip) voiced = undefined;
    else dropVoiced();
    if (!context || !mic.value || hold || !text) return false;
    if (purpose === 'question' && replay && (replay.question !== question || replay.role !== role)) replay = undefined;
    const saved = purpose === 'question' ? replay : undefined;
    interrupt();
    disarm();
    overlapped = false;
    replyAt = clip ? performance.now() : 0;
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
      turn.play(text);
    }, purpose));
    talking.value = true;
    phase.value = '准备播报';
    try {
      await current.play(
        (signal) => {
          if (saved)
            return Promise.resolve(new Response(saved.pcm.slice(0), { headers: { 'Content-Type': 'application/octet-stream' } }));
          if (!clip) return requestSpeech(text, role, signal, channel);
          signal.addEventListener('abort', () => clip.cancel.abort());
          return clip.response;
        },
        !saved && purpose === 'question'
          ? (pcm) => {
              if (playback === current) replay = { question, role, pcm: pcm.buffer as ArrayBuffer };
            }
          : undefined,
        !!saved,
      );
      if (playback !== current) return overlapped;
      closePlayback('ended');
      mark('tts_end');
    } catch (error) {
      if (playback !== current) return overlapped;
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
    return false;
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
    resumed,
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
    handOver,
    mayReply,
    release,
  };
}
