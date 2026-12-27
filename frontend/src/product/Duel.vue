<script setup lang="ts">
/** 当场对质的入口：选一段代码，然后对着它说话。 */
import { computed, onMounted, ref } from 'vue';
import { LoaderCircle } from 'lucide-vue-next';
import CodePicker from './CodePicker.vue';
import DuelBoard from './DuelBoard.vue';
import GapList from './GapList.vue';
import { duel, type Board, type BoardBrief } from './duel';
import { mind, type Gap, type Pick, type Session } from './mind';
import { errText } from './model';
import { writeDraft } from './draft';
import { place } from './route';
import { removing } from './undo';
import './mind.css';
import './echo.css';
import './duel.css';

const props = defineProps<{ mission?: string; identify: () => Promise<void>; signed: boolean; voice: boolean; online: boolean }>();
const emit = defineEmits<{ (e: 'recall', value: Session): void; (e: 'retell', gap: Gap): void }>();
const board = ref<Board>();
const first = ref<'say' | 'listen'>('say');
const gap = ref<string>();
const gaps = ref<Gap[]>([]);
const recent = ref<BoardBrief[]>([]);
const boards = computed(() => recent.value.filter((b) => !removing.has('duel:' + b.id)).slice(0, 6));
const busy = ref('');
const issue = ref('');

async function refresh() {
  if (!props.signed) return;
  const [g, r] = await Promise.allSettled([mind.gaps(), duel.recent()]);
  if (g.status === 'fulfilled') gaps.value = g.value.items;
  if (r.status === 'fulfilled') recent.value = r.value;
}
function show(value?: Board, side: 'say' | 'listen' = 'say', retest?: string) {
  first.value = side;
  gap.value = retest;
  board.value = value;
  // 回到同一段代码时保留正在看的那次核对。
  place.duel = !value ? [] : place.duel[0] === value.id ? place.duel : [value.id];
  if (!value) void refresh();
  window.scrollTo({ top: 0, behavior: 'instant' });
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
const start = (pick: Pick) => act('start', async () => {
  show(await duel.open(pick));
  if (pick.source) writeDraft('lz.code');
});
const reopen = (id: string) => act('open', async () => show(await duel.read(id)));
onMounted(async () => {
  if (!props.signed) return;
  await refresh();
  const [id] = place.duel;
  if (id && !board.value && !busy.value) {
    try {
      show(await duel.read(id));
    } catch {
      place.duel = [];
    }
  }
});
/** 首页的快速体验先让面试官说。错位清单过来时，直接考上次说错的那一处。 */
async function begin(seed: { sample?: string; gap?: Gap }) {
  show();
  if (seed.gap) {
    const found = seed.gap;
    await act('open', async () => show(await duel.read(found.source.board!), 'listen', found.id));
    if (issue.value) issue.value = '这段代码的记录已经删掉，没法再考这一处。可以从错位清单里删除它。';
  } else if (seed.sample) {
    const name = seed.sample;
    await act('start', async () => show(await duel.open({ entry: name, sample: name }), 'listen'));
  }
}
defineExpose({ home: () => show(), begin });
</script>

<template>
  <DuelBoard v-if="board" :key="board.id + first + (gap || '')" :board="board" :voice="voice" :online="online" :first="first" :gap="gap" @leave="show()" @changed="refresh" @recall="emit('recall', $event)" />
  <main v-else class="lz-board duel-home">
    <header class="mind-intro">
      <h1>这句话，你的代码认吗</h1>
      <p>面试时你会说“超时会重试三次”“失败了会回滚”。先说给自己的代码听。它会真的跑一遍，告诉你哪句站得住，哪句一追问就垮。</p>
    </header>
    <div class="mind-cols">
      <div class="lz-stack" :aria-busy="!!busy">
        <p v-if="busy === 'start'" class="mind-working" role="status"><LoaderCircle class="spin" />正在真实执行各种情形，通常几秒…</p>
        <p v-if="issue" class="lz-error" role="alert">{{ issue }}</p>
        <CodePicker :mission="mission" :identify="identify" :signed="signed" :busy="!!busy" ask="说哪个函数？" go="就说它" @pick="start">
          <template #privacy>代码在本服务的受限子进程里执行，外部调用全部换成替身。你开口说之后，这个函数和你说的话会发给模型，用来写检查。</template>
        </CodePicker>
      </div>
      <div class="lz-stack">
        <section class="lz-card echo-why">
          <h2>两种玩法</h2>
          <dl>
            <div><dt>我来说</dt><dd>说一段话，先押站不站得住，再一句一句揭晓。错了给反例，对了可查看试过的代码改动和结果</dd></div>
            <div><dt>面试官说</dt><dd>TA说几句，有真有假，看你会不会跟着点头</dd></div>
          </dl>
        </section>
        <GapList here="claim" v-if="gaps.length" :gaps="gaps" @start="emit('recall', $event)" @retell="emit('retell', $event)" @claim="begin({ gap: $event })" @changed="refresh" />
        <section v-if="boards.length" class="lz-card mind-recent">
          <h2>最近对过的</h2>
          <button v-for="item in boards" :key="item.id" :disabled="!!busy" @click="reopen(item.id)">
            <code>{{ item.title }}</code><small>{{ item.said ? '说过' + item.said + '次' : '还没说' }}</small>
          </button>
        </section>
      </div>
    </div>
  </main>
</template>
