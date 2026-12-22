<script setup lang="ts">
/** 脑内代码的入口：选一个函数，猜几种情形，看心里那份代码和真实代码差在哪一行。 */
import { computed, onMounted, ref } from 'vue';
import { LoaderCircle } from 'lucide-vue-next';
import CodePicker from './CodePicker.vue';
import GapList from './GapList.vue';
import MindPlay from './MindPlay.vue';
import MindReveal from './MindReveal.vue';
import { mind, type Brief, type Gap, type Pick, type Session } from './mind';
import { errText } from './model';
import './mind.css';

const props = defineProps<{ mission?: string; identify: () => Promise<void>; signed: boolean }>();
const emit = defineEmits<{ (e: 'interview'): void; (e: 'retell', gap: Gap): void; (e: 'claim', gap: Gap): void }>();
const KEY = 'lz.mind';
const session = ref<Session>();
const covered = ref(true);
const gaps = ref<Gap[]>([]);
const recent = ref<Brief[]>([]);
const busy = ref('');
const issue = ref('');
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
  const [g, r] = await Promise.allSettled([mind.gaps(), mind.recent()]);
  if (g.status === 'fulfilled') gaps.value = g.value.items;
  if (r.status === 'fulfilled') recent.value = r.value;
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
/** 示例的代码本来就没见过，不盖住。 */
const start = (pick: Pick, from: string) =>
  act('start', async () => show(await mind.start({ ...pick, mode: from !== 'sample' && covered.value ? 'closed' : 'open' })));
const reopen = (item: Brief) => act('open', async () => show(await mind.read(item.id)));
const kindText = (item: Brief) => item.state === 'asking' ? '还没猜完' : item.kind === 'gap' ? '找到一处差异' : item.kind === 'aligned' ? '理解一致' : '说不准';
onMounted(async () => {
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
  const samples = await mind.samples().catch(() => []);
  const item = samples.find((s) => s.name === name) || samples[0];
  if (item) await start({ entry: item.entry, sample: item.name }, 'sample');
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
        <CodePicker :mission="mission" :identify="identify" :signed="signed" :busy="!!busy" ask="猜哪个函数？" go="开始猜" @pick="start">
          <label class="lz-agree"><input v-model="covered" type="checkbox" />猜的时候盖住代码，更接近真实面试</label>
          <template #privacy>代码只在本服务的隔离进程里执行，不发给任何模型。外部调用全部换成替身，不会真的发请求或写库。</template>
        </CodePicker>
      </div>
      <div class="lz-stack">
        <p v-if="due" class="mind-due" role="status">有{{ due }}处错位今天该再验</p>
        <GapList :gaps="gaps" @start="show" @retell="emit('retell', $event)" @claim="emit('claim', $event)" @changed="refresh" />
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
