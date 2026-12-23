// 在虚拟时钟上跑真正的通话模块：麦克风每80毫秒一包，听写终稿比末音晚750毫秒，都由脚本给出。
import { build } from 'esbuild';
import { mkdtemp } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const source = process.env.CALL_SOURCE || fileURLToPath(new URL('../src/product/useCall.ts', import.meta.url));
const outfile = join(await mkdtemp(join(tmpdir(), 'lizhi-call-')), 'call.mjs');
globalThis.localStorage ??= { getItem: () => null, setItem() {}, removeItem() {} };
await build({
  entryPoints: [source], bundle: true, outfile, format: 'esm', platform: 'browser', logLevel: 'error',
  define: { 'process.env.NODE_ENV': '"production"', 'import.meta.env': '{}', __VUE_OPTIONS_API__: 'false',
    __VUE_PROD_DEVTOOLS__: 'false', __VUE_PROD_HYDRATION_MISMATCH_DETAILS__: 'false' },
  nodePaths: [fileURLToPath(new URL('../node_modules', import.meta.url))],
});
const { useCall } = await import(pathToFileURL(outfile).href);
const settle = () => new Promise((resolve) => setImmediate(resolve));

class Clock {
  now = 100000;
  timers = new Map();
  id = 0;
  set = (fn, ms = 0) => (this.timers.set(++this.id, { at: this.now + Math.max(0, ms), fn }), this.id);
  clear = (id) => this.timers.delete(id);
  async run(ms) {
    const end = this.now + ms;
    for (;;) {
      await settle();
      const next = [...this.timers].filter(([, t]) => t.at <= end).sort((a, b) => a[1].at - b[1].at || a[0] - b[0])[0];
      if (!next) break;
      this.timers.delete(next[0]);
      this.now = next[1].at;
      next[1].fn();
    }
    this.now = end;
    await settle();
  }
}

const QUESTION = '重复提交的时候，怎么判断是同一次？';

/** prepare：停顿时是否能提前备追问，录像时不能；给数字就是最多收几份。expected：这一问至少要讲多少秒。tts：合成要多久。 */
export async function openCall({ prepare = false, expected = 0, tts = 500 } = {}) {
  const clock = new Clock();
  const log = [];
  let level = 0, socket, node, sent = 0, serial = 0, drafts = prepare === true ? Infinity : +prepare;
  const at = () => clock.now;
  const track = () => ({ stop() {}, enabled: true });
  const audio = track();
  const passive = () => ({ connect: (to) => to, disconnect() {} });
  class FakeAudio {
    audioWorklet = { addModule: async () => {} };
    destination = {};
    get currentTime() { return clock.now / 1000; }
    async resume() {}
    async close() {}
    createMediaStreamSource = passive;
    createAnalyser = () => ({ ...passive(), getFloatTimeDomainData: (a) => a.fill(level), getByteFrequencyData() {} });
    createGain = () => ({ ...passive(), gain: { value: 0, cancelScheduledValues() {}, setTargetAtTime() {} } });
    createBuffer = (_, length, rate) => {
      const data = new Float32Array(length);
      return { duration: length / rate, sampleRate: rate, getChannelData: () => data };
    };
    createBufferSource() {
      let timer;
      const self = {
        ...passive(),
        start: (when = 0) => {
          log.push({ at: Math.max(clock.now, when * 1000), sound: self.buffer.duration < 0.3 ? 'ack' : 'question' });
          timer = clock.set(() => self.onended?.(), Math.max(0, when * 1000 - clock.now) + self.buffer.duration * 1000);
        },
        stop: () => (clock.clear(timer), log.push({ at: clock.now, stopped: true })),
      };
      return self;
    }
  }
  const globals = {
    window: globalThis, setTimeout: clock.set, clearTimeout: clock.clear, performance: { now: at },
    AudioContext: FakeAudio,
    AudioWorkletNode: class { constructor() { node = this; this.port = {}; Object.assign(this, passive()); } },
    WebSocket: class {
      static OPEN = 1;
      readyState = 1;
      bufferedAmount = 0;
      constructor() { socket = this; clock.set(() => this.onopen(), 5); }
      send(data) { if (typeof data === 'string' && data.includes('consent')) clock.set(() => this.onmessage({ data: '{"type":"ready"}' }), 5); }
      close() {}
    },
    navigator: { mediaDevices: { getUserMedia: async () => ({ getTracks: () => [audio], getAudioTracks: () => [audio], getVideoTracks: () => [] }) } },
    localStorage: { getItem: () => '' }, sessionStorage: { getItem: () => null, setItem() {} },
    location: { origin: 'http://room' },
    fetch: (url, { body, signal }) => new Promise((resolve, reject) => {
      const { text } = JSON.parse(body), ack = text.startsWith('嗯');
      log.push({ at: clock.now, ...(ack ? { fetched: 'ack' } : { fetched: text }) });
      signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')));
      const pcm = new Int16Array(24000 * (ack ? 0.25 : 3)).fill(900);
      clock.set(() => resolve(new Response(pcm.buffer)), ack ? 10 : tts);
    }),
  };
  for (const [name, value] of Object.entries(globals)) Object.defineProperty(globalThis, name, { value, configurable: true, writable: true });

  const me = { answer: '', heard: '', submitted: [], prepared: false, call: undefined, onSubmit: undefined };
  const hear = (text) => { me.answer += text; me.heard += text; };
  me.call = useCall('/live/x', hear, () => {
    me.submitted.push({ at: clock.now, answer: me.answer });
    log.push({ at: clock.now, submitted: me.answer });
    me.onSubmit?.();
  }, () => {}, hear, {
    stable: () => { if (!me.prepared && drafts-- > 0) { me.prepared = true; log.push({ at: clock.now, prepare: true }); } },
    invalidate: () => { me.prepared = false; },
    holding: () => me.prepared,
  }, undefined, () => ({ answer: me.answer, expected: me.expected }));
  me.expected = expected;
  const mic = () => {
    node?.port.onmessage?.({ data: { pcm: new ArrayBuffer(2560), rms: level } });
    if (me.call.mic.value) sent += 80;
    clock.set(mic, 80);
  };
  clock.set(mic, 80);
  void me.call.start(false);
  await clock.run(200);
  const asr = (type, id, text, begin, end = null) => socket.onmessage({ data: JSON.stringify({ type, id, text, begin, end }) });
  return Object.assign(me, {
    log, clock, asr, now: at,
    /** 已经送出多少毫秒的音频，识别结果里的begin就按它算。 */
    sentMs: () => sent,
    /** 说一段话，结束时停在末音。终稿过late毫秒才到。loud给低了就只有字、测不到音量。 */
    async say(text, ms = 1600, loud = 0.1, late = 750) {
      const id = 's' + ++serial, begin = sent;
      level = loud;
      clock.set(() => asr('partial', id, text.slice(0, Math.ceil(text.length / 2)), begin), Math.min(400, ms / 2));
      await clock.run(ms);
      level = 0;
      me.silentFrom = clock.now;
      const end = sent;
      clock.set(() => asr('final', id, text, begin, end), late);
    },
    quiet: (ms) => clock.run(ms),
    /** 面试官先把一句话说完，应声也在这时备好。 */
    async greet() {
      void me.call.speak('先请你做个自我介绍。', '技术一面');
      await clock.run(6000);
      log.length = 0;
    },
    /** 照面试间的做法接话：交卷后想think毫秒，再换题、出声。改之前交卷就闭麦，等回来直接出声。 */
    converse(think = 3000) {
      me.onSubmit = async () => {
        const { call } = me, listening = !!call.handOver;
        if (listening) call.handOver();
        else {
          call.acknowledge();
          call.block(true);
        }
        await new Promise((resolve) => setTimeout(resolve, think));
        if (!listening) call.block(false);
        else if (!(await call.mayReply(QUESTION, '技术一面'))) return call.release();
        me.answer = '';
        call.changeTurn();
        log.push({ at: clock.now, revealed: true });
        me.overlapped = await call.speak(QUESTION, '技术一面');
      };
    },
    noise: async (ms) => { level = 0.1; await clock.run(ms); level = 0; },
    /** 末音之后多久交的卷。 */
    waited: () => me.submitted.at(-1) && me.submitted.at(-1).at - me.silentFrom,
    /** 末音之后多久听到追问。 */
    replied: () => log.filter((x) => x.sound === 'question').at(-1)?.at - me.silentFrom,
    sounds: (kind) => log.filter((x) => x.sound === kind),
    close: () => me.call.stop(),
  });
}
