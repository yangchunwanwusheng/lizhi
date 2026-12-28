<script setup lang="ts">
/** 脑内代码的入口：选一个函数，猜几种情形，看心里那份代码和真实代码差在哪一行。 */
import { computed, onMounted, ref } from 'vue';
import { LoaderCircle, X } from 'lucide-vue-next';
import CodePicker from './CodePicker.vue';
import GapList from './GapList.vue';
import MindPlay from './MindPlay.vue';
import MindReveal from './MindReveal.vue';
import { mind, type Brief, type Gap, type Pick, type Session } from './mind';
import { errText } from './model';
import { writeDraft } from './draft';
import { place } from './route';
import { removeLater, removing } from './undo';
import './mind.css';

/** still是没有后端的试看页：只有现成的题，不放自己的代码，也没有清单。 */
const props = defineProps<{ mission?: string; identify: () => Promise<void>; signed: boolean; online: boolean; still?: boolean }>();
const emit = defineEmits<{ (e: 'interview'): void; (e: 'retell', gap: Gap): void; (e: 'claim', gap: Gap): void }>();
const session = ref<Session>();
const covered = ref(true);
const plain = ref(true);
const gaps = ref<Gap[]>([]);
const recent = ref<Brief[]>([]);
const busy = ref('');
const issue = ref('');
const due = computed(() => gaps.value.filter((g) => g.due).length);
const listed = computed(() => recent.value.filter((r) => !removing.has('mind:' + r.id)).slice(0, 6));
const drop = (item: Brief) => removeLater('mind:' + item.id, '“' + item.title + '”这次预测', async (init) => {
  await mind.remove(item.id, init);
  await refresh();
});

function show(value?: Session) {
  session.value = value;
  place.mind = value ? [value.id] : [];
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
/** 示例的代码没见过，盖住之前先给读一遍的时间。 */
const start = (pick: Pick, from: string) =>
  act('start', async () => {
    show(await mind.start({ ...pick, mode: covered.value ? 'closed' : 'open', plain: plain.value }));
    if (from === 'paste') writeDraft('lz.code');
  });
const reopen = (item: Brief) => act('open', async () => show(await mind.read(item.id)));
const kindText = (item: Brief) => item.state === 'asking' ? '还没猜完' : item.kind === 'gap' ? '找到一处差异' : item.kind === 'aligned' ? '这几题没发现明显误解' : '说不准';
onMounted(async () => {
  if (!props.signed) return;
  await refresh();
  const [id] = place.mind;
  if (id) {
    try {
      session.value = await mind.read(id);
    } catch {
      place.mind = [];
    }
  }
});
/** 揭晓页上记下或验过一处，子标签上的条数马上跟着变。 */
function adopt(value: Session) {
  session.value = value;
  void refresh();
}
/** 首页的快速体验：直接开始一个短的示例。 */
const tasting = ref(false);
async function begin(name: string) {
  show();
  tasting.value = true;
  try {
    const samples = await mind.samples().catch(() => []);
    const item = samples.find((s) => s.name === name) || samples[0];
    if (item) await start({ entry: item.entry, sample: item.name }, 'sample');
  } finally {
    tasting.value = false;
  }
}
defineExpose({ home: () => show(), begin, resume: show });
</script>

<template>
  <MindPlay v-if="session?.state === 'asking'" :key="session.id" :session="session" @update="show" @leave="show()" />
  <MindReveal v-else-if="session" :key="session.id" :session="session" @update="adopt" @leave="show()" @again="show" @interview="emit('interview')" :still="still"><slot name="after" /></MindReveal>
  <main v-else class="lz-board mind-home">
    <header class="mind-intro">
      <h1>你以为的代码，和它真正做的事</h1>
      <p>选一个{{ still ? '' : '自己写过的' }}函数，猜几种情形的结果。猜完告诉你，心里那份代码和真实代码差在哪一行。</p>
    </header>
    <!-- 从首页点进来直接出题，等的几秒里不摆选函数的表单，免得以为还要自己填。 -->
    <p v-if="tasting" class="mind-working" role="status"><LoaderCircle class="spin" />正在真实执行各种情形，通常几秒…</p>
    <div v-else :class="{ 'mind-cols': !still }">
      <div class="lz-stack" :aria-busy="!!busy">
        <p v-if="busy === 'start' && !still" class="mind-working" role="status"><LoaderCircle class="spin" />正在真实执行各种情形，通常几秒…</p>
        <p v-if="issue" class="lz-error" role="alert">{{ issue }}</p>
        <CodePicker :mission="mission" :identify="identify" :signed="signed" :busy="!!busy" :still="still" ask="猜哪个函数？" go="开始猜" @pick="start">
          <div class="mind-prefs">
            <label class="lz-agree"><input v-model="covered" type="checkbox" />猜的时候盖住代码，更接近真实面试</label>
            <label v-if="online" class="lz-agree"><input v-model="plain" type="checkbox" />把题目说成人话。函数签名、说明和执行结果会发给模型</label>
          </div>
          <template #privacy>代码在本服务的受限子进程里执行，函数体不发给任何模型。外部调用全部换成替身，不会真的发请求或写库。</template>
        </CodePicker>
      </div>
      <div v-if="!still" class="lz-stack">
        <p v-if="due" class="mind-due" role="status">有{{ due }}处错位今天该再验</p>
        <GapList here="code" :gaps="gaps" @start="show" @retell="emit('retell', $event)" @claim="emit('claim', $event)" @changed="refresh" />
        <section v-if="listed.length" class="lz-card mind-recent">
          <h2>最近猜过的</h2>
          <div v-for="item in listed" :key="item.id" class="recent-row">
            <button :disabled="!!busy" @click="reopen(item)"><code>{{ item.title }}</code><small>{{ kindText(item) }}</small></button>
            <button class="row-drop" :aria-label="'删除这次预测：' + item.title" @click="drop(item)"><X /></button>
          </div>
        </section>
      </div>
    </div>
  </main>
</template>
