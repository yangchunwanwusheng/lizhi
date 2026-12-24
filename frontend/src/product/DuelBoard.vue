<script setup lang="ts">
/** 左边是代码，右边是说话的人。你说，代码来对；或者面试官说，你来拆。 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { ArrowLeft, LoaderCircle, Mic, Square } from 'lucide-vue-next';
import { HttpError } from '../api';
import DuelPart from './DuelPart.vue';
import DuelRound from './DuelRound.vue';
import LineRun from './LineRun.vue';
import RichText from './RichText.vue';
import { duel, headline, shaky, versus, type Board, type Duel, type DuelBrief, type Part, type Round } from './duel';
import { mind, type Session } from './mind';
import { errText, uid } from './model';
import { readDraft, writeDraft } from './draft';
import { place } from './route';
import { removeLater } from './undo';
import { useDictation } from './useDictation';

const props = defineProps<{ board: Board; voice: boolean; online: boolean; first: 'say' | 'listen'; gap?: string }>();
const emit = defineEmits<{ (e: 'leave' | 'changed'): void; (e: 'recall', value: Session): void }>();
const side = ref<'say' | 'listen'>(props.first);
const draftKey = 'lz.duel.text.' + props.board.id;
const text = ref(readDraft(draftKey));
const run = ref<Duel>();
const previous = ref<Duel>();
const round = ref<Round | undefined>(props.board.round || undefined);
const past = ref<DuelBrief[]>(props.board.duels);
const kept = ref<number[]>([]);
const picked = ref('');
const seen = ref(-1);
const trace = ref<number[]>([]);
const busy = ref('');
const issue = ref('');
const box = ref<HTMLTextAreaElement>();
const heading = ref<HTMLElement>();
let request = uid();
let timer = 0;
const mic = useDictation((words) => (text.value += words));
const top = computed(() => props.board.code.line);
const chars = computed(() => text.value.replace(/\s/g, '').length);
const parts = computed(() => run.value?.parts || []);
const focus = computed(() => parts.value.find((p) => p.id === picked.value));
const heard = computed(() => (side.value === 'listen' && seen.value >= 0 ? round.value?.items[seen.value] : undefined));
/** 代码面板上标出的行：撑着这句话的，或者和你以为的不一样的。 */
const marks = computed(() => {
  if (side.value === 'listen') {
    const x = heard.value;
    if (x?.stance === undefined) return [];
    return x.truth && x.props?.length ? x.props.map((r) => r.line) : [x.line!];
  }
  const p = focus.value;
  return !p ? [] : p.kind === 'holds' ? (p.props || []).map((r) => r.line) : p.belief?.mend ? [p.belief.mend.line] : [];
});
const tone = computed(() => (side.value === 'listen' ? (heard.value?.truth === false ? 'mine' : 'real') : focus.value && shaky(focus.value) ? 'mine' : 'real'));
const caption = computed(() => {
  if (trace.value.length) return '刚刚真实执行时走过的行';
  if (!marks.value.length) return '代码';
  return tone.value === 'real' ? '标出的行撑着这句话' : '标出的行和这句话对不上';
});
const rel = (n: number) => n - top.value + 1;

async function act(name: string, job: () => Promise<void>) {
  if (busy.value) return;
  busy.value = name;
  issue.value = '';
  try {
    await job();
  } catch (e) {
    issue.value = errText(e);
  } finally {
    busy.value = '';
  }
}
/** 核完一句就揭晓一句。默认展开第一句站不住的。 */
function show(value: Duel) {
  run.value = value;
  const ready = value.parts.filter((p) => p.kind !== 'pending');
  if (!ready.some((p) => p.id === picked.value)) picked.value = '';
  if (!picked.value || (value.state === 'done' && !touched)) {
    const best = ready.find((p) => p.kind === 'fails') || ready.find((p) => p.kind === 'partial' || p.kind === 'ask') || ready[0];
    if (best) picked.value = best.id;
  }
}
let touched = false;
/** 对质的结论先出，还原他心里的代码慢慢来，都等完才停。 */
const guessing = (value: Duel) => value.parts.some((p) => p.belief?.state === 'running');
function poll(id: string, wait = 450) {
  clearTimeout(timer);
  timer = window.setTimeout(async () => {
    if (run.value?.id !== id) return;
    if (busy.value) return poll(id);
    const checking = run.value.state === 'running';
    try {
      const next = await duel.claim(id);
      if (run.value?.id !== id) return;
      if (busy.value) return poll(id);
      show(next);
      if (next.state === 'running') return poll(id);
      if (guessing(next)) poll(id, 1500);
      if (!checking) return;
      past.value = (await duel.read(props.board.id)).duels;
      void nextTick(() => heading.value?.focus({ preventScroll: true }));
    } catch (e) {
      if (e instanceof HttpError && e.status === 404) return void (run.value = undefined);
      poll(id, 2500);
    }
  }, wait);
}
function follow(value: Duel) {
  clearTimeout(timer);
  place.duel = [props.board.id, value.id];
  picked.value = '';
  touched = false;
  trace.value = [];
  show(value);
  if (value.state === 'running' || guessing(value)) poll(value.id);
}
watch(text, (value) => {
  request = uid();
  writeDraft(draftKey, run.value ? '' : value);
});
const say = (bet: Duel['bet']) => act('say', async () => {
  mic.stop();
  follow(await duel.say(props.board.id, text.value.trim(), bet, previous.value?.id, request));
  writeDraft(draftKey);
  previous.value = undefined;
});
function reword() {
  previous.value = run.value;
  text.value = run.value!.text;
  run.value = undefined;
  place.duel = [props.board.id];
  writeDraft(draftKey, text.value);
  trace.value = [];
  void nextTick(() => box.value?.focus());
}
function fresh() {
  previous.value = undefined;
  text.value = '';
  run.value = undefined;
  place.duel = [props.board.id];
  trace.value = [];
  void nextTick(() => box.value?.focus());
}
const reopen = (id: string) => act('open', async () => follow(await duel.claim(id)));
const stop = () => act('stop', async () => show(await duel.stop(run.value!.id)));
const scope = (part: Part, covers: boolean) => act('scope', async () => show(await duel.scope(run.value!.id, part.id, covers, part.proof![0].scenario)));
const keep = (part: Part) => act('keep', async () => { show(await duel.keep(run.value!.id, part.id)); emit('changed'); });
const own = (part: Part, mine: boolean) => act('own', async () => { show(await duel.own(run.value!.id, part.id, mine)); emit('changed'); });
const retry = (part: Part) => act('mend', async () => { show(await duel.mend(run.value!.id, part.id)); poll(run.value!.id); });
const quiz = (gap: string) => act('quiz', async () => emit('recall', await mind.retest(gap)));
function toggle(part: Part) {
  touched = true;
  trace.value = [];
  picked.value = picked.value === part.id ? '' : part.id;
}
const live = (scenario: number, part?: Part) => act('run', async () => {
  trace.value = (await duel.run(props.board.id, scenario, part && { claim: run.value!.id, part: part.id })).lines.map(rel);
});
const deal = (gap?: string) => act('round', async () => {
  round.value = await duel.round(props.board.id, gap);
  kept.value = [];
  seen.value = -1;
  trace.value = [];
});
const answer = (item: number, agree: boolean) => act('answer', async () => {
  round.value = await duel.answer(props.board.id, round.value!.id, item, agree);
  seen.value = item;
  trace.value = [];
  if (round.value.settled) emit('changed');
});
const keepSaid = (item: number) => act('keep', async () => {
  await duel.keepSaid(props.board.id, round.value!.id, item);
  kept.value = [...kept.value, item];
  emit('changed');
});
function turn(next: 'say' | 'listen') {
  side.value = next;
  trace.value = [];
  issue.value = '';
  if (next === 'listen' && !round.value) void deal();
}
function remove() {
  removeLater('duel:' + props.board.id, '这段代码和说过的话', (init) => duel.remove(props.board.id, init));
  emit('leave');
}
const clock = (n: number) => Math.floor(n / 60) + ':' + String(n % 60).padStart(2, '0');
onMounted(() => {
  if (props.gap) return void deal(props.gap);
  // 刷新或换个标签页回来：接着看网址里那次，或者还没核完的那次。
  const claim = place.duel[1] || past.value.find((d) => d.state === 'running')?.id;
  if (claim) void reopen(claim);
  else if (side.value === 'listen' && !round.value) void deal();
});
onBeforeUnmount(() => clearTimeout(timer));
</script>

<template>
  <main class="lz-board duel-board">
    <div class="lz-split duel-top">
      <button class="lz-link" @click="emit('leave')"><ArrowLeft />换一段代码</button>
      <span class="lz-note">{{ board.title }} · 已在{{ board.scenarios }}种情形里真实执行过</span>
    </div>
    <div class="mind-cols">
      <div class="lz-stack">
        <div class="lz-segment" role="group" aria-label="谁来说">
          <button :aria-pressed="side === 'say'" @click="turn('say')">我来说</button>
          <button :aria-pressed="side === 'listen'" @click="turn('listen')">面试官说</button>
        </div>
        <p v-if="issue" class="lz-error" role="alert">{{ issue }}</p>

        <template v-if="side === 'say'">
          <section v-if="!run" class="lz-card duel-talk">
            <h2>{{ previous ? '改口再说一遍' : '像面试时那样，说说它会怎么做' }}</h2>
            <p v-if="!online" class="echo-recorded" role="note">还没有接上模型，暂时听不懂你自己说的话。可以先切到“面试官说”，那一半只靠执行，不需要模型。</p>
            <textarea ref="box" v-model="text" rows="4" maxlength="600" aria-label="你想说的话" placeholder="例如：下游超时会重试三次，每次等得更久。其他错误直接抛出，不会重试。" />
            <p v-if="mic.partial.value" class="echo-partial" aria-hidden="true">{{ mic.partial.value }}</p>
            <div v-if="voice" class="echo-mic">
              <button v-if="!mic.live.value" class="lz-link" :disabled="mic.opening.value || !!busy" @click="mic.start"><component :is="mic.opening.value ? LoaderCircle : Mic" :class="{ spin: mic.opening.value }" />{{ mic.opening.value ? '正在连接…' : '开口说' }}</button>
              <button v-else class="lz-link live" @click="mic.stop"><Square />说完了</button>
              <span v-if="mic.live.value" class="echo-clock" role="timer">{{ clock(mic.seconds.value) }}</span>
              <small>{{ chars }}字</small>
            </div>
            <p v-if="mic.notice.value" class="lz-error" role="alert">{{ mic.notice.value }}</p>
            <div v-if="!previous && !text" class="duel-hints">
              <span class="lz-note">不知道说什么？挑一句，有真有假</span>
              <button v-for="hint in board.hints" :key="hint" class="echo-idea" @click="text = hint.replaceAll('`', '')"><RichText :text="hint" /></button>
            </div>
            <div class="duel-bet">
              <span>先押一把，这话站得住吗？</span>
              <div class="lz-row">
                <button class="lz-primary" :disabled="chars < 4 || !!busy || mic.live.value || !online" @click="say('holds')">站得住</button>
                <button class="lz-secondary" :disabled="chars < 4 || !!busy || mic.live.value || !online" @click="say('breaks')">没把握</button>
              </div>
            </div>
          </section>

          <section v-else class="lz-card duel-verdict" :data-state="run.state">
            <p class="duel-quote">“{{ run.text }}”</p>
            <h2 ref="heading" tabindex="-1" aria-live="polite">{{ headline(run) }}<small v-if="versus(run)">{{ versus(run) }}</small></h2>
            <p v-if="run.before" class="lz-note">上一遍{{ run.before.checked }}句里有{{ run.before.holds }}句站得住。</p>
            <div v-if="run.state === 'running' && !parts.length" class="echo-decider"><LoaderCircle class="spin" /><p>正在把话拆成能单独核对的几句</p></div>
            <p v-if="run.state === 'failed'">{{ run.why }}</p>
            <ol v-if="parts.length" class="duel-parts">
              <DuelPart v-for="part in parts" :key="part.id" :part="part" :open="picked === part.id" :kept="!!run.kept?.includes(part.id)" :busy="busy"
                @toggle="toggle(part)" @run="live($event, part)" @scope="scope(part, $event)" @keep="keep(part)" @own="own(part, $event)" @retry="retry(part)" @quiz="quiz" />
            </ol>
            <div class="lz-row duel-next">
              <button v-if="run.state === 'running'" class="lz-link" :disabled="!!busy" @click="stop">不查了</button>
              <template v-else>
                <button class="lz-primary" @click="reword">{{ run.state === 'failed' ? '再试一次' : '改口再说一遍' }}</button>
                <button class="lz-link" @click="fresh">说点别的</button>
              </template>
            </div>
          </section>

          <section v-if="!run && past.length" class="lz-card mind-recent">
            <h2>对着它说过的</h2>
            <button v-for="item in past.slice(0, 5)" :key="item.id" :disabled="!!busy" @click="reopen(item.id)">
              <span>{{ item.text }}</span><small>{{ item.state === 'done' ? item.holds + '/' + item.checked + '句站得住' : item.state === 'running' ? '正在核对' : '没核完' }}</small>
            </button>
          </section>
        </template>

        <template v-else>
          <DuelRound v-if="round" :key="round.id" :round="round" :busy="busy" :kept="kept" @answer="answer" @run="live($event)" @keep="keepSaid" @again="deal()" @look="seen = $event; trace = []" />
          <p v-else-if="busy === 'round'" class="mind-working" role="status"><LoaderCircle class="spin" />面试官正在看你的代码…</p>
          <p class="lz-note">这几句由真实执行的结果写成，每句假话都是一种常见的误解。这一半不使用模型。</p>
        </template>
      </div>

      <aside class="duel-code">
        <LineRun :code="board.code.text" :start="top" :lines="trace" :tone="tone" :mark="marks.map(rel)" :label="caption" />
        <p v-if="board.skipped.length" class="lz-note">函数上的{{ board.skipped.join('、') }}没有计入执行，它可能改变结果。</p>
        <details class="duel-about"><summary>它是怎么判断的</summary>
          <p>先把外部调用换成替身，在{{ board.scenarios }}种情形里真实执行这个函数，再准备{{ board.versions }}个只改动一处的版本，用来试一句话有没有说到点子上。</p>
          <p>几位各管一段，谁都不能单独下结论。审读员读代码，说出疑点在哪；检查员照着疑点安排输入，由程序真的跑一遍；挑刺员专门找能推翻它的情形。</p>
          <p>复核员看不到代码，只对着跑出来的结果，看和你说的合不合。读代码的认为不对，没看代码的几位里多数也看出对不上，才会说你错。一票对一票时，再仔细看一遍；还说不到一块儿，就由你来定这句话包不包括那种情形。</p>
          <p>说错的那句，再试着猜你心里的代码是怎么写的：还原员改掉一处，程序放进同样的情形里真跑，没看代码的几位觉得这下和你说的合上了，才摆给你看。猜得对不对由你说。</p>
          <p>没覆盖到的输入不在结论里。真实的网络、数据库和并发也可能带来别的结果。</p>
        </details>
        <button class="lz-link duel-drop" :disabled="!!busy" @click="remove">删掉这段代码和说过的话</button>
      </aside>
    </div>
  </main>
</template>
