// 在虚拟时钟上跑真正的面试间：整个Room.vue连同通话模块。服务端、麦克风、听写、播报和摄像头都由脚本给出，不联网，也不真的等。
import { build } from 'esbuild';
import { mkdtemp, readFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { basename, dirname, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { compileScript, parse } from 'vue/compiler-sfc';
import { Clock } from './virtualClock.mjs';

const source = process.env.ROOM_SOURCE || fileURLToPath(new URL('../src/product/Room.vue', import.meta.url));
const outfile = join(await mkdtemp(join(tmpdir(), 'lizhi-room-')), 'room.mjs');
globalThis.localStorage ??= { getItem: () => null, setItem() {}, removeItem() {} };
await build({
  stdin: {
    contents: `export { default as Room } from './${basename(source)}'; export { createRenderer, h, shallowReactive } from 'vue';`,
    resolveDir: dirname(source), loader: 'ts',
  },
  bundle: true, outfile, format: 'esm', platform: 'browser', logLevel: 'error',
  nodePaths: [fileURLToPath(new URL('../node_modules', import.meta.url))],
  define: { 'process.env.NODE_ENV': '"production"', 'import.meta.env': '{}', __VUE_OPTIONS_API__: 'true',
    __VUE_PROD_DEVTOOLS__: 'false', __VUE_PROD_HYDRATION_MISMATCH_DETAILS__: 'false' },
  plugins: [{ name: 'room', setup(b) {
    // 只编面试间本身。子组件、图标和画面分析换成空的。
    b.onLoad({ filter: /\.vue$/ }, async ({ path }) => {
      if (basename(path) !== basename(source)) return { contents: 'export default { render: () => null }', loader: 'js' };
      const { descriptor } = parse(await readFile(path, 'utf8'), { filename: path });
      return { contents: compileScript(descriptor, { id: 'room', inlineTemplate: true }).content, loader: 'ts', resolveDir: dirname(path) };
    });
    b.onResolve({ filter: /^lucide-vue-next$|\/delivery\/camera$/ }, ({ path }) => ({ path, namespace: 'stub' }));
    b.onLoad({ filter: /.*/, namespace: 'stub' }, ({ path }) => ({ loader: 'js', contents: path === 'lucide-vue-next'
      ? 'module.exports = new Proxy({}, { get: (_, name) => name !== "__esModule" && { name, render: () => null } })'
      : 'export const inspectCamera = () => ({ reset() {}, close() {} })' }));
  } }],
});

// 页面节点只记属性和文字，够找按钮、读题面就行。
globalThis.HTMLButtonElement ??= class {};
class Element extends HTMLButtonElement {
  constructor(tag, text = '') { super(); Object.assign(this, { tag, text, children: [], parent: null, props: {}, on: {}, open: false }); }
  addEventListener(type, fn) { (this.on[type] ??= []).push(fn); }
  removeEventListener() {}
  get isConnected() { return true; }
  get textContent() { return this.tag === '#comment' ? '' : this.text + this.children.map((c) => c.textContent).join(''); }
  getClientRects() { return [{}]; }
  focus() {}
  matches() { return false; }
  contains(other) { return other === this || this.children.some((c) => c.contains(other)); }
  showModal() { this.open = true; }
  close() { this.open = false; }
  get inert() { return !!this.props.inert || !!this.parent?.inert; }
  * all() { yield this; for (const c of this.children) yield * c.all(); }
}
const page = { hidden: false, body: {}, addEventListener() {}, removeEventListener() {} };
const { Room, createRenderer, h, shallowReactive } = await import(pathToFileURL(outfile).href);
const detach = (el) => { el.parent?.children.splice(el.parent.children.indexOf(el), 1); el.parent = null; };
const { createApp } = createRenderer({
  patchProp: (el, key, _, value) => { el.props[key] = value; },
  insert(el, parent, anchor) {
    detach(el);
    parent.children.splice(anchor ? parent.children.indexOf(anchor) : parent.children.length, 0, el);
    el.parent = parent;
  },
  remove: detach,
  createElement: (tag) => new Element(tag), createText: (text) => new Element('#text', text), createComment: () => new Element('#comment'),
  setText: (el, text) => { el.text = text; }, setElementText: (el, text) => { el.children = []; el.text = text; },
  parentNode: (el) => el.parent, nextSibling: (el) => el.parent?.children[el.parent.children.indexOf(el) + 1] ?? null,
  setScopeId() {},
});

const STAGES = [
  { id: 'resume', title: '项目经历', host: '技术面试官', round: '技术一面', minutes: 8, opening: '你做过哪项重要取舍？' },
  { id: 'design', title: '方案设计', host: '技术负责人', round: '技术二面', minutes: 8, opening: '哪一条限制最影响你的方案？' },
  { id: 'questions', title: '反问', host: '技术负责人', round: '技术二面', minutes: 3, opening: '你有什么想问的？' },
];

/** 照后端的约定记账：版本号、并进上一答、退回环节、同一次提交只记一遍。交接时问的那句只跟着当前环节走。 */
class Server {
  turns = [];
  merged = new Set();
  handoffs = [];
  revision = 1;
  index = 0;
  constructor(clock, think, next) { Object.assign(this, { clock, think, next }); }
  visible() { return this.turns.filter((t) => !this.merged.has(t.turn_id)); }
  state() {
    const handoff = this.handoffs.at(-1);
    const stages = STAGES.map((s, i) => (i === this.index && handoff ? { ...s, opening: handoff.line, lead_in: handoff.lead_in } : s));
    return structuredClone({
      mission: { id: 'm1' }, counterfactual_turns: this.visible(),
      interview_session: { session_id: 's1', revision: this.revision, status: 'running', duration_minutes: 30, elapsed_seconds: 0,
        agenda: { index: this.index, spent_seconds: 0, budget_seconds: 600,
          plan: { live: { kind: 'full' }, profile: { language: 'zh' }, material: { origin: 'example' }, stages } } },
    });
  }
  prepare(packet) { this.prepared = { id: packet.client_submission_id, at: this.clock.now }; }
  /** 提前备过同一份的，只等剩下的时间。 */
  wait(packet) {
    return this.prepared?.id === packet.client_submission_id ? Math.max(0, this.prepared.at + this.think - this.clock.now) : this.think;
  }
  answer(packet) {
    const last = this.visible().at(-1);
    if (packet.expected_revision !== this.revision || (packet.continues && last?.turn_id !== packet.continues)) return;
    let moved = 1;
    if (packet.continues) {
      this.merged.add(last.turn_id);
      if (last.move_to) { this.index--; this.handoffs.pop(); moved++; }
    }
    const { opening, id } = this.state().interview_session.agenda.plan.stages[this.index];
    const before = this.visible().findLast((t) => t.stage_id === id);
    const turn = { ...packet, session_id: 's1', turn_id: 't' + (this.turns.length + 1), stage_id: id, next_action: 'clarify',
      question: packet.continues ? last.question : before?.followup_question || opening,
      followup_question: '第' + (this.turns.length + 1) + '次追问：重复提交的时候，怎么判断是同一次？', ...this.next?.(packet, this.turns.length) };
    this.turns.push(turn);
    if (turn.move_to) { this.index++; this.handoffs.push({ line: turn.followup_question, lead_in: turn.lead_in }); moved = 2; }
    this.revision += moved;
    return turn;
  }
}

/**
 * video：开着摄像头录像，这时不提前备追问。think：模型要想多久。next(提交, 第几次)：改写这次的回话。
 * leak：没戴耳机，面试官的话漏进麦克风，听写照它给的写法认出来。
 */
export async function openRoom(options = {}) {
  const { video = false, think = 3000, next, leak, whole = false, clock = new Clock(), store = new Map() } = options;
  const server = options.server ?? new Server(clock, think, next);
  const log = [], calls = [];
  let level = 0, echo = 0, socket, node, sent = 0, serial = 0, asked = '', gone = false, leaking;
  const passive = () => ({ connect: (to) => to, disconnect() {} });
  const wait = (ms) => new Promise((resolve) => clock.set(resolve, ms));
  const hear = (at, type, id, text, begin, end = null) => {
    const to = socket;
    return clock.set(() => to === socket && to.onmessage?.({ data: JSON.stringify({ type, id, text, begin, end }) }), at);
  };
  // 面试官念到哪，听写就跟到哪，字比声音晚半秒。whole时整句一段，否则一个分句一段。
  function leakInto(text, ms) {
    const per = ms / text.length, since = clock.now, at = sent;
    echo = 0.04;
    clock.set(() => { echo = 0; }, ms);
    const clauses = [...text.matchAll(whole ? /.+/g : /[^，。：？]+[，。：？]?/g)].map(({ 0: clause, index }) => {
      const id = 'echo' + ++serial, from = index * per + 100, to = (index + clause.length) * per, heard = leak(clause), timers = [];
      for (let t = from + 400; t < to; t += 400) timers.push(hear(t + 500, 'partial', id, heard.slice(0, Math.ceil((t - from) / per)), at + from));
      timers.push(hear(to + 750, 'final', id, heard, at + from, at + to));
      return { id, from, to, heard, timers };
    });
    // 播报停了，或本人也说起来了：后面的不再漏。正漏到一半的那段返回出去，本人的话会和它认成同一段。
    leaking = () => {
      const passed = clock.now - since, rest = clauses.filter((c) => passed < c.to), open = rest.find((c) => passed > c.from);
      echo = 0;
      leaking = undefined;
      rest.forEach((c) => c.timers.forEach(clock.clear));
      return open && { id: open.id, begin: at + open.from, text: open.heard.slice(0, Math.floor((passed - open.from) / per)) };
    };
  }
  class FakeAudio {
    sampleRate = 16000;
    audioWorklet = { addModule: async () => {} };
    destination = {};
    get currentTime() { return clock.now / 1000; }
    async resume() {}
    async close() {}
    createMediaStreamSource = passive;
    createAnalyser = () => ({ ...passive(), getFloatTimeDomainData: (a) => a.fill(Math.max(level, echo)), getByteFrequencyData() {} });
    createGain = () => ({ ...passive(), gain: { value: 0, cancelScheduledValues() {}, setTargetAtTime() {} } });
    createBuffer = (_, length, rate) => { const data = new Float32Array(length); return { duration: length / rate, sampleRate: rate, getChannelData: () => data }; };
    createBufferSource() {
      let timer;
      const self = { ...passive(),
        start: (when = 0) => {
          const ms = self.buffer.duration * 1000, ack = ms < 300;
          log.push(ack ? { at: clock.now, sound: 'ack' } : { at: clock.now, sound: 'question', text: asked, ms });
          if (!ack && leak) leakInto(asked, ms);
          timer = clock.set(() => self.onended?.(), Math.max(0, when * 1000 - clock.now) + ms);
        },
        stop: () => {
          const open = leaking?.();
          if (open?.text) hear(750, 'final', open.id, open.text, open.begin, sent);
          clock.clear(timer);
          log.push({ at: clock.now, stopped: true });
        } };
      return self;
    }
  }
  async function answer(packet) {
    calls.push({ at: clock.now, ...packet });
    // fault：交卷这一次出什么岔子。lost是半路丢了，数字是服务端明确回的错误。
    if (server.fault) {
      await wait(200);
      if (server.fault === 'lost') await new Promise(() => {});
      return [server.fault, { detail: '服务暂时没有响应。' }];
    }
    await wait(server.wait(packet));
    const turn = server.answer(packet);
    return turn ? [200, turn] : [409, { detail: '面试状态已更新，请核对当前题目。' }];
  }
  async function route(url, body) {
    if (url.endsWith('/say')) {
      const ack = body.text.startsWith('嗯');
      await wait(ack ? 10 : 500);
      if (!ack) asked = body.text;
      return new Response(new Int16Array(24000 * (ack ? 0.25 : 3)).fill(900).buffer);
    }
    await wait(20);
    let result = [200, {}];
    if (url.includes('/state/')) result = [200, server.state()];
    if (url.endsWith('/challenge')) calls.push(body);
    if (url.endsWith('/prepare-answer')) { server.prepare(body); result = [202, { prepared: true }]; }
    if (url.endsWith('/answer')) result = await answer(body);
    return new Response(JSON.stringify(result[1]), { status: result[0], headers: { 'Content-Type': 'application/json' } });
  }
  const track = (kind) => ({ kind, enabled: true, stop() {} });
  const storage = (map) => ({ getItem: (k) => map.get(k) ?? null, setItem: (k, v) => map.set(k, String(v)), removeItem: (k) => map.delete(k) });
  const globals = {
    window: globalThis, document: page, setTimeout: clock.set, clearTimeout: clock.clear, setInterval: clock.every, clearInterval: clock.clear,
    performance: { now: () => clock.now }, scrollTo() {}, AudioContext: FakeAudio,
    MediaRecorder: class { state = 'inactive'; start() { this.state = 'recording'; } stop() { this.state = 'inactive'; } },
    AudioWorkletNode: class { constructor() { node = this; this.port = {}; Object.assign(this, passive()); } },
    WebSocket: class {
      static OPEN = 1;
      readyState = 1;
      bufferedAmount = 0;
      constructor() { socket = this; sent = 0; clock.set(() => this.onopen?.(), 5); }
      send(data) {
        if (typeof data !== 'string') sent += data.byteLength / 32;
        else if (data.includes('consent')) clock.set(() => this.onmessage?.({ data: '{"type":"ready"}' }), 5);
      }
      close() {}
    },
    navigator: { mediaDevices: { getUserMedia: async (want) => {
      const tracks = ['audio', 'video'].filter((kind) => want[kind]).map(track), of = (kind) => () => tracks.filter((t) => t.kind === kind);
      return { getTracks: () => tracks, getAudioTracks: of('audio'), getVideoTracks: of('video') };
    } } },
    localStorage: storage(store), sessionStorage: storage(new Map()), location: { origin: 'http://room' },
    AbortSignal: { ...AbortSignal, timeout: () => new AbortController().signal },
    // 页面关掉以后，服务端照常把那次请求做完，只是没人收结果。
    fetch: (url, { body, signal } = {}) => new Promise((resolve, reject) => {
      signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')));
      route(url, body && JSON.parse(body)).then((response) => gone || resolve(response), reject);
    }),
  };
  for (const [name, value] of Object.entries(globals)) Object.defineProperty(globalThis, name, { value, configurable: true, writable: true });

  const shell = shallowReactive({ state: server.state() });
  const reload = async () => (shell.state = await (await fetch('/api/studio/state/m1')).json());
  const app = createApp({ render: () => h(Room, { state: shell.state, prefs: { mode: video ? 'video' : 'voice', record: video }, voice: true, ai: true, reload }) });
  app.config.warnHandler = () => {};
  const root = new Element('#root');
  app.mount(root);
  let timer;
  const mic = () => {
    node?.port.onmessage?.({ data: { pcm: new ArrayBuffer(2560), rms: Math.max(level, echo) } });
    timer = clock.set(mic, 80);
  };
  mic();
  const find = (test) => [...root.all()].find(test);
  const room = {
    log, calls, clock, server, store, hear, mixed: [], now: () => clock.now, sentMs: () => sent, quiet: (ms) => clock.run(ms),
    /** 说一段话，结束时停在末音。字从begins起算，终稿晚late毫秒。 */
    async say(text, ms = 5000, { loud = 0.1, late = 750 } = {}) {
      const open = leaking?.(), id = open?.id ?? 's' + ++serial, begin = open?.begin ?? sent, before = open?.text ?? '';
      if (before) room.mixed.push(before);
      level = loud;
      hear(Math.min(400, ms / 2), 'partial', id, before + text.slice(0, Math.ceil(text.length / 2)), begin);
      await clock.run(ms);
      level = 0;
      room.silentFrom = clock.now;
      hear(late, 'final', id, before + text, begin, sent);
    },
    async noise(ms) { level = 0.06; await clock.run(ms); level = 0; },
    async until(done, limit = 30000) { for (let t = 0; t < limit && !done(); t += 20) await clock.run(20); },
    /** 等面试官开始问下一句。 */
    async asked() { const n = room.questions().length; await room.until(() => room.questions().length > n); return room.questions().at(-1); },
    questions: () => log.filter((x) => x.sound === 'question'),
    answers: () => server.visible().map((t) => t.answer),
    heading: () => find((el) => el.tag === 'h1').textContent,
    text: () => root.textContent,
    label: () => find((el) => el.props.class === 'lz-state').textContent,
    draft: () => find((el) => el.props.class === 'lz-captions')?.children[0].textContent.trim() ?? '',
    alert: () => find((el) => el.tag === 'button' && el.textContent === '核对进度')?.parent.textContent,
    async click(name) {
      const el = find((x) => x.tag === 'button' && x.textContent.trim() === name);
      if (!el || el.props.disabled || el.inert) throw Error('点不了' + name);
      el.props.onClick({ currentTarget: el });
      await clock.run(0);
    },
    async close() { gone = true; app.unmount(); clock.clear(timer); await clock.run(0); },
    /** 刷新页面：本机草稿和服务端都还在。 */
    async refresh(away = 1000) { await room.close(); await clock.run(away); return openRoom({ ...options, clock, server, store }); },
  };
  // 开场先把第一问念完。
  if (!options.server) await room.quiet(5000);
  return room;
}
