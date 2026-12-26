<script setup lang="ts">
/** 你走之后：先写下希望被记住的事，再讲，再猜，最后听没看过简历的人怎么转述。 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { ArrowRight, LoaderCircle, Mic, Plus, Square, Trash2, X } from 'lucide-vue-next';
import { HttpError } from '../api';
import EchoResult from './EchoResult.vue';
import { echo, type Echo, type EchoBrief, type EchoSample, type Sources, type StartEcho } from './echo';
import GapList from './GapList.vue';
import { mind, type Gap, type Session } from './mind';
import { errText, uid } from './model';
import { useDictation } from './useDictation';
import { readDraft, writeDraft } from './draft';
import { place } from './route';
import { removeLater, removing } from './undo';
import './mind.css';
import './echo.css';

const props = defineProps<{ mission?: string; identify: () => Promise<void>; signed: boolean; voice: boolean }>();
const emit = defineEmits<{ (e: 'recall', value: Session): void; (e: 'claim', gap: Gap): void }>();
const DRAFT = 'lz.echo.draft';
const run = ref<Echo>();
const from = ref<Echo['kind']>('talk');
const text = ref('');
const points = ref<string[]>(['']);
const guess = ref<number>();
const talk = ref('');
const picked = ref('');
const gap = ref<Gap>();
const samples = ref<EchoSample[]>([]);
const sources = ref<Sources>({ talks: [], ideas: [] });
const recent = ref<EchoBrief[]>([]);
const gaps = ref<Gap[]>([]);
const busy = ref('');
const issue = ref('');
let request = uid();
let timer = 0;

const wanted = computed(() => points.value.map((p) => p.trim()).filter((p) => p.length >= 2));
const chars = computed(() => text.value.replace(/\s/g, '').length);
const sample = computed(() => samples.value.find((s) => s.name === picked.value));
const ideas = computed(() => sources.value.ideas.filter((i) => !points.value.some((p) => p.trim() === i.text)));
const heardEnough = computed(() => (from.value === 'talk' ? chars.value >= 20 : from.value === 'session' ? !!talk.value : !!sample.value));
const ready = computed(() => wanted.value.length > 0 && heardEnough.value && guess.value !== undefined && !busy.value && !mic.live.value && !mic.opening.value);
const missing = computed(() => {
  if (!wanted.value.length) return '先写下至少一件希望他们记住的事';
  if (mic.live.value) return '讲完后先停下收音';
  if (!heardEnough.value) return from.value === 'talk' ? '再讲两三句' : '选一段话';
  return guess.value === undefined ? '先猜一下，再揭晓' : '';
});
const mic = useDictation((words) => (text.value += words));

// 从错位清单来的那一遍是临时的，不能盖掉正在写的草稿。
watch([points, text], () => {
  if (from.value !== 'talk' || gap.value) return;
  const written = text.value || points.value.some((p) => p.trim());
  writeDraft(DRAFT, written ? JSON.stringify({ points: points.value, text: text.value }) : '');
}, { deep: true });
watch([wanted, from], () => {
  if (guess.value !== undefined && guess.value > wanted.value.length) guess.value = undefined;
});
watch([points, text, from, talk, picked, guess], () => (request = uid()), { deep: true });

function show(value?: Echo) {
  clearTimeout(timer);
  run.value = value;
  place.echo = !value ? [] : [value.recorded ? 'recorded-' + picked.value : value.id];
  window.scrollTo({ top: 0, behavior: 'instant' });
  if (value?.state === 'running') poll(value.id);
  if (!value) void refresh();
}
/** 结果页上把一件事记进清单后，子标签上的条数马上跟着变。 */
function adopt(value: Echo) {
  run.value = value;
  void refresh();
}
/** 听众还在听时隔半秒看一次。断网时放慢，不丢进度。 */
function poll(id: string, wait = 450) {
  clearTimeout(timer);
  timer = window.setTimeout(async () => {
    if (run.value?.id !== id) return;
    try {
      const next = await echo.read(id);
      if (run.value?.id !== id) return;
      run.value = next;
      if (next.state === 'running') poll(id);
    } catch (e) {
      if (e instanceof HttpError && e.status === 404) return show();
      poll(id, 2500);
    }
  }, wait);
}
async function refresh() {
  if (!props.signed) return;
  const [r, s, g] = await Promise.allSettled([echo.recent(), props.mission ? echo.sources(props.mission) : Promise.resolve({ talks: [], ideas: [] }), mind.gaps()]);
  if (r.status === 'fulfilled') recent.value = r.value;
  if (g.status === 'fulfilled') gaps.value = g.value.items;
  if (s.status === 'fulfilled') {
    sources.value = s.value;
    if (!talk.value) talk.value = s.value.talks[0]?.id || '';
  }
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
const start = () => act('start', async () => {
  const body: StartEcho = { kind: from.value, points: wanted.value, guess: guess.value };
  if (from.value === 'session') Object.assign(body, { mission_id: props.mission, session_id: talk.value });
  if (from.value === 'sample') body.sample = picked.value;
  if (from.value === 'talk') Object.assign(body, { text: text.value, mission_id: props.mission || undefined, gap_id: gap.value?.id });
  try {
    show(await echo.start(body, request));
    gap.value = undefined;
    if (body.kind === 'talk') writeDraft(DRAFT);
  } catch (e) {
    // 没接模型时，示例改放一次存下来的真实记录，页面上会写明。
    if (!(e instanceof HttpError && e.status === 503 && sample.value?.recorded && from.value === 'sample')) throw e;
    show({ ...(await echo.recorded(picked.value)), guess: guess.value ?? null });
  }
});
function useSample(item: EchoSample) {
  from.value = 'sample';
  picked.value = item.name;
  points.value = [...item.points];
  guess.value = undefined;
}
function choose(kind: Echo['kind']) {
  if (kind === from.value) return;
  mic.stop();
  from.value = kind;
  guess.value = undefined;
  if (kind === 'sample') useSample(sample.value || samples.value[0]);
  else if (sample.value && points.value.join() === sample.value.points.join()) points.value = [''];
}
function addIdea(idea: string) {
  const empty = points.value.findIndex((p) => !p.trim());
  if (empty >= 0) points.value[empty] = idea;
  else if (points.value.length < 4) points.value.push(idea);
}
function drop(index: number) {
  points.value.splice(index, 1);
  if (!points.value.length) points.value.push('');
}
const reopen = (item: EchoBrief) => act('open', async () => show(await echo.read(item.id)));
const kept = computed(() => recent.value.filter((item) => !removing.has('echo:' + item.id)));
const forget = (item: EchoBrief) => removeLater('echo:' + item.id, '一条听众记录', (init) => echo.remove(item.id, init));
const day = (at: string) => new Date(at).toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric' });
const clock = (n: number) => Math.floor(n / 60) + ':' + String(n % 60).padStart(2, '0');

function restoreDraft() {
  try {
    const draft = JSON.parse(readDraft(DRAFT) || 'null');
    points.value = draft?.points?.length ? draft.points : [''];
    text.value = draft?.text || '';
  } catch {
    /* 草稿损坏时从头开始 */
  }
}
onMounted(async () => {
  restoreDraft();
  const [id] = place.echo;
  if (id?.startsWith('recorded-') && !run.value) {
    picked.value = id.slice(9);
    try {
      show(await echo.recorded(picked.value));
    } catch {
      place.echo = [];
    }
  }
  void echo.samples().then((rows) => (samples.value = rows)).catch(() => undefined);
  if (!props.signed) return;
  await refresh();
  if (id && !id.startsWith('recorded-') && !run.value) {
    try {
      show(await echo.read(id));
    } catch {
      place.echo = [];
    }
  }
});
onBeforeUnmount(() => clearTimeout(timer));

/** 从复盘、首页或错位清单过来时，直接停在对应的一步。 */
async function begin(seed: { session?: string; sample?: string; gap?: Gap } = {}) {
  if (gap.value) restoreDraft();
  show();
  guess.value = undefined;
  gap.value = seed.gap;
  if (seed.gap) {
    from.value = 'talk';
    points.value = [seed.gap.thought];
    text.value = '';
  } else if (seed.session) {
    from.value = 'session';
    await refresh();
    talk.value = sources.value.talks.some((t) => t.id === seed.session) ? seed.session : sources.value.talks[0]?.id || '';
  } else if (seed.sample) {
    if (!samples.value.length) samples.value = await echo.samples().catch(() => []);
    const item = samples.value.find((s) => s.name === seed.sample) || samples.value[0];
    if (item) useSample(item);
  }
}
defineExpose({ home: () => show(), begin });
</script>

<template>
  <EchoResult v-if="run" :key="run.id" :run="run" :voice="voice" @update="adopt" @open="show" @leave="show()" />
  <main v-else class="lz-board echo-home">
    <header class="mind-intro">
      <h1>你走之后，他们会怎么说你</h1>
      <p>拍板的人往往没听过你说话，只听到同事的转述。请三位没看过你简历的人听完，看你最在意的几件事，有几件真的被带了出去。</p>
    </header>
    <div class="mind-cols">
      <div class="lz-stack" :aria-busy="!!busy">
        <section class="lz-card echo-step">
          <h2><i aria-hidden="true">1</i>{{ gap ? '这次要让他们记住' : from === 'sample' ? 'TA最希望他们记住什么' : '你最希望他们记住什么' }}</h2>
          <ol v-if="gap || from === 'sample'" class="echo-points given"><li v-for="p in wanted" :key="p">{{ p }}</li></ol>
          <template v-else>
            <p class="lz-note">一件事写一句，写成你希望别人复述时说的样子。听众看不到这些。</p>
            <ol class="echo-points">
              <li v-for="(_, i) in points" :key="i">
                <textarea v-model="points[i]" :rows="Math.max(1, Math.ceil(points[i].length / 38))" maxlength="200" :aria-label="'第' + (i + 1) + '件事'" @keydown.enter="(e: KeyboardEvent) => { if (e.isComposing) return; e.preventDefault(); if (points.length < 4 && points[i].trim()) points.push(''); }"
                  :placeholder="['例如：检索的重排是我自己写的，不是调现成接口', '例如：用200条真实问题测过，答对率从61%提到78%', '例如：向量库是队友搭的，我没有参与', ''][i]" />
                <button v-if="points.length > 1" :aria-label="'去掉第' + (i + 1) + '件事'" @click="drop(i)"><X /></button>
              </li>
            </ol>
          </template>
          <div v-if="!gap && from !== 'sample'" class="echo-ideas">
            <button v-if="points.length < 4" class="lz-link" @click="points.push('')"><Plus />再加一件</button>
            <template v-if="ideas.length && points.length < 5">
              <span class="lz-note">从你确认过的档案里选</span>
              <button v-for="idea in ideas.slice(0, 5)" :key="idea.text" class="echo-idea" :disabled="points.length >= 4 && points.every((p) => p.trim())" @click="addIdea(idea.text)">{{ idea.text }}</button>
            </template>
          </div>
        </section>

        <section class="lz-card echo-step">
          <h2><i aria-hidden="true">2</i>{{ gap ? '再讲一遍' : '让他们听哪段话' }}</h2>
          <div v-if="!gap" class="lz-segment" role="group" aria-label="选择来源">
            <button :aria-pressed="from === 'talk'" @click="choose('talk')">现在就讲</button>
            <button v-if="sources.talks.length" :aria-pressed="from === 'session'" @click="choose('session')">刚做完的面试</button>
            <button v-if="samples.length" :aria-pressed="from === 'sample'" @click="choose('sample')">先听示例</button>
          </div>

          <template v-if="from === 'talk'">
            <p class="lz-note">想象面试官说：“介绍一下你最近做的项目。”用60到90秒讲给他听。</p>
            <div class="echo-talk" :class="{ on: mic.live.value }">
              <textarea v-model="text" rows="7" maxlength="8000" aria-label="你讲的话" :placeholder="voice ? '点下面的按钮开口讲，字会出现在这里。也可以直接打字或粘贴。' : '把你会说的话写在这里，也可以粘贴一段问答。'" />
              <p v-if="mic.partial.value" class="echo-partial" aria-hidden="true">{{ mic.partial.value }}</p>
            </div>
            <div class="echo-mic">
              <template v-if="voice">
                <button v-if="!mic.live.value" class="lz-secondary" :disabled="mic.opening.value || !!busy" @click="act('mic', mic.start)">
                  <component :is="mic.opening.value ? LoaderCircle : Mic" :class="{ spin: mic.opening.value }" />{{ mic.opening.value ? '正在连接…' : text ? '接着讲' : '开口讲' }}
                </button>
                <button v-else class="lz-secondary live" @click="mic.stop"><Square />讲完了</button>
                <span v-if="mic.live.value" class="echo-level" :style="{ '--level': mic.level.value }" aria-hidden="true"><i v-for="n in 5" :key="n" /></span>
                <span v-if="mic.live.value" class="echo-clock" role="timer">{{ clock(mic.seconds.value) }}</span>
              </template>
              <small>{{ chars }}字</small>
            </div>
            <p v-if="mic.notice.value" class="lz-error" role="alert">{{ mic.notice.value }}</p>
            <p v-if="voice" class="lz-note">声音发给百炼转成文字，不保存录音。</p>
          </template>

          <fieldset v-else-if="from === 'session'" class="mind-functions">
            <legend class="sr-only">选一场面试</legend>
            <label v-for="(item, i) in sources.talks" :key="item.id">
              <input v-model="talk" type="radio" name="echo-talk" :value="item.id" />
              <span><b>{{ item.latest ? '最近一场' : '往前第' + (i + 1) + '场' }}</b><small>{{ item.answers }}段回答 · {{ item.chars }}字</small></span>
            </label>
          </fieldset>

          <template v-else>
            <ul class="mind-shelf echo-samples">
              <li v-for="item in samples" :key="item.name">
                <button :aria-pressed="picked === item.name" @click="useSample(item)"><b>{{ item.title }}</b><span>{{ item.summary }}</span></button>
              </li>
            </ul>
            <div v-if="sample" class="echo-sample-text" tabindex="0" role="region" aria-label="TA是这样讲的">
              <p v-for="(line, i) in sample.text.split('\n')" :key="i" :class="{ them: line.startsWith('面试官') }">{{ line }}</p>
            </div>
          </template>
        </section>
      </div>
      <aside class="lz-stack">
        <section class="lz-card echo-step">
          <h2><i aria-hidden="true">3</i>先猜：{{ wanted.length > 1 ? '这' + wanted.length + '件里，几件能传到拍板的人那里？' : '这件事能传到拍板的人那里吗？' }}</h2>
          <div class="echo-guess" role="group" aria-label="你的猜测">
            <button v-for="n in Math.max(1, wanted.length) + 1" :key="n" :aria-pressed="guess === n - 1" :disabled="!wanted.length" @click="guess = n - 1">
              {{ wanted.length > 1 ? n - 1 + '件' : n === 1 ? '传不到' : '能传到' }}
            </button>
          </div>
          <p v-if="issue" class="lz-error" role="alert">{{ issue }}</p>
          <div class="mind-begin">
            <button class="lz-primary" :disabled="!ready" @click="start">
              <LoaderCircle v-if="busy === 'start'" class="spin" />{{ busy === 'start' ? '正在请他们进来…' : '请他们听' }}<ArrowRight v-if="busy !== 'start'" />
            </button>
            <span class="lz-note">{{ missing || '大约六秒' }}</span>
          </div>
        </section>
        <section class="lz-card echo-why">
          <h2>他们是谁</h2>
          <dl>
            <div><dt>技术负责人</dt><dd>关心你亲手做了什么，结果怎么知道的</dd></div>
            <div><dt>招聘同事</dt><dd>不写代码，听不懂的词就当没听懂</dd></div>
            <div><dt>隔壁组负责人</dt><dd>懂技术，但完全不了解你的项目</dd></div>
            <div><dt>拍板的人</dt><dd>没听过你说话，只看得到前三位的转述</dd></div>
          </dl>
          <p class="lz-note">他们由模型扮演，彼此看不到对方，也看不到你的简历和你写下的那几件事。</p>
        </section>
        <GapList here="retell" v-if="gaps.length" :gaps="gaps" @start="emit('recall', $event)" @retell="begin({ gap: $event })" @claim="emit('claim', $event)" @changed="refresh" />
        <section v-if="kept.length" class="lz-card mind-recent">
          <h2>最近听过的</h2>
          <div v-for="item in kept.slice(0, 6)" :key="item.id" class="recent-row">
            <button :disabled="!!busy" @click="reopen(item)">
              <span>{{ item.remember || item.title }}</span><small>{{ day(item.created_at) }} · {{ item.state === 'done' ? item.landed + '/' + item.total + '件传到' : item.state === 'running' ? '正在听' : '没听完' }}</small>
            </button>
            <button class="row-drop" :aria-label="'删除记录：' + (item.remember || item.title)" @click="forget(item)"><Trash2 /></button>
          </div>
        </section>
      </aside>
    </div>
  </main>
</template>
