<script setup lang="ts">
/** 脑内代码的入口：选一个函数，猜几种情形，看心里那份代码和真实代码差在哪一行。 */
import { computed, onMounted, ref, watch } from 'vue';
import { ArrowRight, FileCode2, LoaderCircle, Shuffle } from 'lucide-vue-next';
import GapList from './GapList.vue';
import MindPlay from './MindPlay.vue';
import MindReveal from './MindReveal.vue';
import { mind, type Brief, type Fn, type Gap, type Pick, type ProjectFn, type Sample, type Session } from './mind';
import { errText } from './model';
import './mind.css';

const props = defineProps<{ mission?: string; identify: () => Promise<void>; signed: boolean }>();
const emit = defineEmits<{ (e: 'interview'): void; (e: 'retell', gap: Gap): void }>();
const KEY = 'lz.mind';
const session = ref<Session>();
const more = ref(false);
const source = ref('');
const fileName = ref('');
const functions = ref<Fn[]>([]);
const chosen = ref('');
const covered = ref(true);
const project = ref<ProjectFn[]>([]);
const samples = ref<Sample[]>([]);
const from = ref(0);
const gaps = ref<Gap[]>([]);
const recent = ref<Brief[]>([]);
const busy = ref('');
const issue = ref('');
const drag = ref(false);
const chooser = ref<HTMLInputElement>();
const topics: Record<string, string> = { rag: '检索与问答', agent: '智能体', web: '后端服务', infra: '任务与可靠性', data: '数据处理' };
const shelf = computed(() => Array.from({ length: Math.min(6, samples.value.length) }, (_, i) => samples.value[(from.value + i) % samples.value.length]));
const due = computed(() => gaps.value.filter((g) => g.due).length);

function remember(id?: string) {
  try {
    if (id) sessionStorage.setItem(KEY, id);
    else sessionStorage.removeItem(KEY);
  } catch {
    /* 本机不允许保存定位时，仍可从最近记录打开 */
  }
}
function show(value?: Session) {
  session.value = value;
  remember(value?.id);
  if (!value) void refresh();
  window.scrollTo({ top: 0, behavior: 'instant' });
}
async function refresh() {
  if (!props.signed) return;
  const [g, r, p] = await Promise.allSettled([mind.gaps(), mind.recent(), props.mission ? mind.project(props.mission) : Promise.resolve([])]);
  if (g.status === 'fulfilled') gaps.value = g.value.items;
  if (r.status === 'fulfilled') recent.value = r.value;
  if (p.status === 'fulfilled') project.value = p.value;
}
async function act(name: string, job: () => Promise<void>) {
  if (busy.value) return;
  busy.value = name;
  issue.value = '';
  try {
    await props.identify();
    await job();
  } catch (e) {
    issue.value = errText(e);
  } finally {
    busy.value = '';
  }
}
let asked = 0;
let timer = 0;
watch(source, (text) => {
  functions.value = [];
  chosen.value = '';
  issue.value = '';
  clearTimeout(timer);
  if (!text.trim()) return;
  const turn = ++asked;
  timer = window.setTimeout(async () => {
    try {
      await props.identify();
      const found = await mind.functions(text);
      if (turn !== asked) return;
      functions.value = found;
      chosen.value = found[0]?.name || '';
      if (!found.length) issue.value = '这段代码里没有适合猜的函数。需要一个带分支、循环、重试或外部调用的函数，140行以内。';
    } catch (e) {
      if (turn === asked) issue.value = errText(e);
    }
  }, 350);
});
async function take(files?: FileList | null) {
  const file = files?.[0];
  if (!file) return;
  if (!/\.py$/i.test(file.name) || file.size > 200_000) {
    issue.value = '请选择200KB以内的Python文件。';
    return;
  }
  fileName.value = file.name;
  source.value = await file.text();
}
const start = (pick: Pick) => act('start', async () => show(await mind.start(pick)));
const startPasted = () => start({ entry: chosen.value, source: source.value, path: fileName.value || 'snippet.py', mission_id: props.mission || undefined, mode: covered.value ? 'closed' : 'open' });
const startProject = (item: ProjectFn) => start({ entry: item.entry, path: item.path, scan_id: item.scan_id, mission_id: props.mission, mode: covered.value ? 'closed' : 'open' });
const startSample = (item: Sample) => start({ entry: item.entry, sample: item.name, mode: 'open' });
const reopen = (item: Brief) => act('open', async () => show(await mind.read(item.id)));
const kindText = (item: Brief) => item.state === 'asking' ? '还没猜完' : item.kind === 'gap' ? '找到一处差异' : item.kind === 'aligned' ? '理解一致' : '说不准';
onMounted(async () => {
  void mind.samples().then((rows) => (samples.value = rows)).catch(() => undefined);
  if (!props.signed) return;
  await refresh();
  const id = sessionStorage.getItem(KEY);
  if (id && /^[0-9a-f]{32}$/.test(id)) {
    try {
      session.value = await mind.read(id);
    } catch {
      remember();
    }
  }
});
/** 首页的快速体验：直接开始一个短的示例。 */
async function begin(name: string) {
  show();
  if (!samples.value.length) samples.value = await mind.samples().catch(() => []);
  const item = samples.value.find((s) => s.name === name) || samples.value[0];
  if (item) await startSample(item);
}
defineExpose({ home: () => show(), begin, resume: show });
</script>

<template>
  <MindPlay v-if="session?.state === 'asking'" :key="session.id" :session="session" @update="show" @leave="show()" />
  <MindReveal v-else-if="session" :key="session.id" :session="session" @update="session = $event" @leave="show()" @again="show" @interview="emit('interview')" />
  <main v-else class="lz-board mind-home">
    <header class="mind-intro">
      <h1>你以为的代码，和它真正做的事</h1>
      <p>选一个自己写过的函数，猜几种情形的结果。猜完告诉你，心里那份代码和真实代码差在哪一行。</p>
    </header>
    <div class="mind-cols">
      <div class="lz-stack" :aria-busy="!!busy">
        <p v-if="busy === 'start'" class="mind-working" role="status"><LoaderCircle class="spin" />正在真实执行各种情形，通常几秒…</p>
        <p v-if="issue" class="lz-error" role="alert">{{ issue }}</p>
        <section v-if="project.length" class="lz-card mind-pick">
          <div>
            <h2>{{ project.every((item) => item.example) ? '示例项目' : '你项目' }}里值得先看的函数</h2>
            <p class="lz-note">分支、重试和外部调用越多，越容易被追问，也越容易记错。</p>
          </div>
          <ul class="mind-shelf wide">
            <li v-for="item in project.slice(0, more ? 14 : 6)" :key="item.scan_id + item.path + item.entry">
              <button :disabled="!!busy" @click="startProject(item)">
                <code>{{ item.entry }}</code><span>{{ item.path }} 第{{ item.line }}行 · {{ item.lines }}行</span>
                <small v-if="item.cited">你在档案里提到过它</small>
              </button>
            </li>
          </ul>
          <button v-if="project.length > 6 && !more" class="lz-link" @click="more = true">看全部{{ project.length }}个</button>
        </section>

        <section class="lz-card mind-pick">
          <div class="lz-split">
            <h2>{{ project.length ? '或者贴一段代码' : '贴一段你写过的代码' }}</h2>
            <button class="lz-link" @click="chooser?.click()"><FileCode2 />{{ fileName || '选择.py文件' }}</button>
          </div>
          <div class="mind-source" :class="{ drag }" @dragover.prevent="drag = true" @dragleave="drag = false"
            @drop.prevent="drag = false; take($event.dataTransfer?.files)">
            <textarea v-model="source" rows="7" spellcheck="false" aria-label="Python代码" placeholder="把一个Python函数或整个文件贴在这里，也可以拖入.py文件" />
            <input ref="chooser" type="file" accept=".py" hidden @change="take(($event.target as HTMLInputElement).files)" />
          </div>
          <fieldset v-if="functions.length" class="mind-functions">
            <legend>猜哪个函数？</legend>
            <label v-for="fn in functions.slice(0, 12)" :key="fn.name">
              <input v-model="chosen" type="radio" name="mind-fn" :value="fn.name" />
              <span><code>{{ fn.name }}</code><small>{{ fn.lines }}行<template v-if="fn.summary"> · {{ fn.summary }}</template></small></span>
            </label>
          </fieldset>
          <div class="mind-begin">
            <button class="lz-primary" :disabled="!chosen || !!busy" @click="startPasted">开始猜<ArrowRight /></button>
            <label class="lz-agree"><input v-model="covered" type="checkbox" />猜的时候盖住代码，更接近真实面试</label>
          </div>
          <p class="lz-note">代码只在本服务的隔离进程里执行，不发给任何模型。外部调用全部换成替身，不会真的发请求或写库。</p>
        </section>

        <section v-if="shelf.length" class="lz-card mind-pick">
          <div class="lz-split">
            <h2>手边没有代码？拿这些试试</h2>
            <button v-if="samples.length > 6" class="lz-link" @click="from = (from + 6) % samples.length"><Shuffle />换一批</button>
          </div>
          <ul class="mind-shelf">
            <li v-for="item in shelf" :key="item.name">
              <button :disabled="!!busy" @click="startSample(item)"><b>{{ item.title }}</b><span>{{ topics[item.topic] }} · {{ item.lines }}行</span></button>
            </li>
          </ul>
          <p class="lz-note">示例是现成的代码，不计入你的个人项目。</p>
        </section>
      </div>
      <div class="lz-stack">
        <p v-if="due" class="mind-due" role="status">有{{ due }}处错位今天该再验</p>
        <GapList :gaps="gaps" @start="show" @retell="emit('retell', $event)" @changed="refresh" />
        <section v-if="recent.length" class="lz-card mind-recent">
          <h2>最近猜过的</h2>
          <button v-for="item in recent.slice(0, 6)" :key="item.id" :disabled="!!busy" @click="reopen(item)">
            <code>{{ item.title }}</code><small>{{ kindText(item) }}</small>
          </button>
        </section>
      </div>
    </div>
  </main>
</template>
