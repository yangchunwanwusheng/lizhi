<script setup lang="ts">
/** 听完之后。拍板的人记住了哪一句，每件事丢在哪一步，改一句再换三位新听众听。 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { ArrowLeft, Check, Download, LoaderCircle, PencilLine, RotateCcw, Square, Trash2, Volume2 } from 'lucide-vue-next';
import { echo, listeners, lostAt, names, pieces, stageHint, stageText, summary, type Echo, type Row, type Who } from './echo';
import { errText, uid } from './model';
import { readDraft, writeDraft } from './draft';
import { removeLater } from './undo';

const props = defineProps<{ run: Echo; voice: boolean }>();
const emit = defineEmits<{ (e: 'update', value: Echo): void; (e: 'open', value: Echo): void; (e: 'leave'): void }>();
const heading = ref<HTMLElement>();
const talkBox = ref<HTMLElement>();
const focus = ref<{ row?: string; who?: Who; line?: number }>({});
const editKey = 'lz.echo.edit.' + props.run.id;
const unsent = (): Record<number, string> | undefined => {
  try {
    return JSON.parse(readDraft(editKey) || 'null') || undefined;
  } catch {
    return undefined;
  }
};
const editing = ref(!!unsent());
const drafts = ref<Record<number, string>>(unsent() || {});
const busy = ref('');
const issue = ref('');
const speaking = ref<Who>();
const player = new Audio();
const clips = new Map<Who, string>();
let queue: Who[] = [];
let request = uid();

const done = computed(() => props.run.state === 'done');
const rows = computed(() => props.run.rows || []);
const total = computed(() => props.run.points.length);
const note = (who: Who) => props.run.notes.find((n) => n.listener === who);
const mine = computed(() => props.run.lines.filter((l) => l.who === 'me'));
const edits = computed(() => mine.value.filter((l) => (drafts.value[l.id] ?? l.text).trim() !== l.text).map((l) => ({ line: l.id, text: drafts.value[l.id].trim() })));
const thinned = computed(() => rows.value.filter((r) => r.stage === 'thinned').length);
const title = computed(() => {
  if (props.run.state === 'failed') return '这次没有听完';
  if (!done.value) return props.run.notes.length ? '你已经离开，他们开始转述' : '他们正在听你讲';
  if (props.run.landed === total.value) return total.value > 1 ? total.value + '件事都传到了' : '这件事传到了';
  if (total.value === 1) return thinned.value ? '这件事只传到一半' : '这件事没有传到';
  return total.value + '件事，传到了' + props.run.landed + '件' + (thinned.value ? '，' + thinned.value + '件传到一半' : '');
});
const guessed = computed(() => {
  const g = props.run.guess;
  if (g === null || g === undefined || !done.value) return '';
  const real = props.run.landed || 0;
  if (total.value === 1) return g === real ? '和你猜的一样。' : g ? '你猜能传到。' : '你猜传不到。';
  return g === real ? '和你猜的一样。' : '你猜的是' + g + '件。';
});
/** 具体漏了什么，来自核对员对照转述写下的话。 */
const missed = (row: Row) => row.stage === 'thinned' ? [...new Set(listeners.map((who) => row.carried[who]?.lost).filter(Boolean))].slice(0, 2).join('；') : '';
const before = (row: Row) => props.run.before?.rows.find((r) => r.id === row.id);
const improved = computed(() => rows.value.filter((r) => r.change === 'better').length);
const over = computed(() => props.run.notes.flatMap((n) => n.over.map((o) => ({ ...o, who: n.listener }))));
/** 断在哪一步，后面的就不再点亮。听反了要看到最后。 */
const past = (row: Row, step: number) => row.stage !== 'reversed' && step > lostAt[row.stage];
const twisted = (row: Row) => listeners.filter((who) => row.carried[who]?.state === 'reversed').map((who) => ({
  who, text: (row.carried[who]!.at.map((i) => note(who)?.lines[i]?.say).filter(Boolean) as string[]).join(''),
}));

/** 选中一件事或一句转述时，在原话里标出它的出处。 */
const lit = computed(() => {
  const row = rows.value.find((r) => r.id === focus.value.row);
  if (row) return row.spans;
  return focus.value.who ? note(focus.value.who)?.lines[focus.value.line!]?.spans || [] : [];
});
const spansOf = (line: number) => lit.value.filter((s) => s.line === line);
function sayOn(who: Who, index: number) {
  if (focus.value.who === who && focus.value.line === index) return true;
  const row = rows.value.find((r) => r.id === focus.value.row);
  const got = row?.carried[who];
  return !!got && got.state !== 'no' && got.at.includes(index);
}
async function look(next: typeof focus.value) {
  const same = JSON.stringify(next) === JSON.stringify(focus.value);
  focus.value = same ? {} : next;
  if (same) return;
  await nextTick();
  talkBox.value?.querySelector('mark')?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
}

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
function hush() {
  queue = [];
  player.pause();
  speaking.value = undefined;
}
async function say(who: Who) {
  speaking.value = who;
  try {
    if (!clips.has(who)) clips.set(who, await echo.voice(props.run.id, who));
    if (speaking.value !== who) return;
    player.src = clips.get(who)!;
    await player.play();
  } catch (e) {
    if (speaking.value === who) issue.value = errText(e);
    hush();
  }
}
player.onended = () => {
  const next = queue.shift();
  if (next) void say(next);
  else speaking.value = undefined;
};
function play(who?: Who) {
  const stop = speaking.value && (!who || speaking.value === who);
  hush();
  issue.value = '';
  if (stop) return;
  queue = who ? [] : listeners.filter((w) => note(w));
  void say(who || queue.shift()!);
}
function edit() {
  hush();
  drafts.value = unsent() || Object.fromEntries(mine.value.map((l) => [l.id, l.text]));
  editing.value = true;
  focus.value = {};
  void nextTick(() => talkBox.value?.querySelector('textarea')?.focus());
}
watch(drafts, () => {
  request = uid();
  writeDraft(editKey, edits.value.length ? JSON.stringify(drafts.value) : '');
}, { deep: true });
function discard() {
  writeDraft(editKey);
  editing.value = false;
}
const again = () => act('again', async () => {
  hush();
  const next = await echo.start({ kind: props.run.kind, previous_id: props.run.id, edits: edits.value }, request);
  writeDraft(editKey);
  emit('open', next);
});
const keep = (row: Row) => act('keep-' + row.id, async () => emit('update', await echo.keep(props.run.id, row.id)));
const dispute = (row: Row, who: Who) => act('dispute', async () => emit('update', await echo.dispute(props.run.id, row.id, who)));
const stop = () => act('stop', async () => emit('update', await echo.stop(props.run.id)));
function remove() {
  const id = props.run.id;
  removeLater('echo:' + id, '这次听众记录', (init) => echo.remove(id, init));
  emit('leave');
}
function save() {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([summary(props.run)], { type: 'text/markdown' }));
  link.download = '你走之后.md';
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}
onMounted(() => heading.value?.focus());
watch(done, (value) => value && void nextTick(() => heading.value?.focus({ preventScroll: true })));
onBeforeUnmount(() => {
  hush();
  for (const url of clips.values()) URL.revokeObjectURL(url);
});
</script>

<template>
  <main class="lz-board echo-result" :data-state="run.state">
    <div class="lz-split echo-top">
      <button class="lz-link" @click="emit('leave')"><ArrowLeft />换一段话</button>
      <span class="lz-note">{{ run.title }}</span>
    </div>
    <p v-if="run.recorded" class="echo-recorded" role="note">这是一次真实运行留下的记录，用的是{{ typeof run.recorded === 'string' ? run.recorded : '当时的模型' }}，不是刚刚听完的结果。接上模型后可以现场再听。</p>
    <h1 ref="heading" tabindex="-1" aria-live="polite">{{ title }}<small v-if="guessed">{{ guessed }}</small></h1>
    <p v-if="run.basis_note" class="lz-note">{{ run.basis_note }}</p>
    <p v-if="issue" class="lz-error" role="alert">{{ issue }}</p>

    <section v-if="run.state === 'failed'" class="lz-card echo-failed">
      <p>{{ run.why }}</p>
      <div class="lz-row"><button class="lz-primary" :disabled="!!busy" @click="again"><RotateCcw />再放一遍</button></div>
    </section>

    <section v-if="run.state !== 'failed'" class="lz-card echo-memory" :class="{ waiting: !run.memory }">
      <p class="lz-note">{{ run.memory ? '拍板的人没听过你说话。看完三段转述，TA记下的是' : '拍板的人在门外，没听到你说话，只看得到下面的转述' }}</p>
      <template v-if="run.memory">
        <blockquote>{{ run.memory.remember }}</blockquote>
        <p v-if="run.before?.memory" class="echo-was"><span>上一遍记下的是</span>{{ run.before.memory.remember }}</p>
        <p class="echo-ask"><span>TA最想追问</span>{{ run.memory.ask }}</p>
      </template>
      <div v-if="run.state === 'running'" class="echo-decider">
        <LoaderCircle class="spin" />
        <p>{{ run.memory ? '正在核对每件事丢在哪一步' : run.notes.length === 3 ? '正在看这三段转述' : '等三位听众说完' }}</p>
        <button class="lz-link" :disabled="!!busy" @click="stop">不听了</button>
      </div>
    </section>

    <section v-if="done" class="lz-card echo-ledger">
      <div class="lz-split">
        <h2>每件事丢在哪一步</h2>
        <p v-if="run.before" class="lz-note">{{ improved ? '和上一遍比，' + improved + '件有了明显变化' : '和上一遍比，看不出明显差别' }}</p>
      </div>
      <ol>
        <li v-for="row in rows" :key="row.id" :data-stage="row.stage" :class="{ on: focus.row === row.id }">
          <button class="echo-thing" :aria-pressed="focus.row === row.id" @click="look({ row: row.id })">
            <b>{{ row.text }}</b><em>{{ stageText[row.stage] }}</em>
          </button>
          <ul class="echo-path" :aria-label="'说出口' + (row.said === 'full' ? '了' : row.said === 'partly' ? '一部分' : '没有') + '，' + row.understood + '位听懂，' + row.full + '位完整带到'">
            <li :data-lost="lostAt[row.stage] === 0"><span>说出口</span><i :class="{ full: row.said === 'full', half: row.said === 'partly' }" /></li>
            <li :data-lost="lostAt[row.stage] === 1" :class="{ past: past(row, 1) }"><span>听懂</span><i v-for="who in listeners" :key="who" :class="{ full: row.heard[who] === 'right' && !past(row, 1) }" :title="names[who]" /></li>
            <li :data-lost="lostAt[row.stage] === 2" :class="{ past: past(row, 2) }"><span>带走</span><i v-for="who in listeners" :key="who" :title="names[who]"
              :class="past(row, 2) ? '' : { full: row.carried[who]?.state === 'full', half: row.carried[who]?.state === 'partly', bad: row.carried[who]?.state === 'reversed' }" /></li>
          </ul>
          <p class="echo-hint">
            <template v-if="row.change && row.change !== 'same' && before(row)"><b :data-change="row.change">{{ row.change === 'better' ? '变好了' : '变差了' }}</b>上一遍是“{{ stageText[before(row)!.stage] }}”。</template>
            <template v-else-if="row.change && before(row)">和上一遍差不多。</template>
            {{ stageHint[row.stage] }}<template v-if="missed(row)">比如：{{ missed(row) }}。</template>
          </p>
          <p v-for="t in twisted(row)" :key="t.who" class="echo-twist">
            <span>{{ names[t.who] }}说：“{{ t.text }}”</span><button v-if="!run.recorded" class="lz-link" :disabled="!!busy" @click="dispute(row, t.who)">判错了？</button>
          </p>
          <div v-if="!run.recorded && row.stage !== 'landed'" class="echo-keep">
            <span v-if="run.kept?.includes(row.id)" class="lz-note"><Check />已记下，明天再讲给新的听众</span>
            <button v-else class="lz-link" :disabled="!!busy" @click="keep(row)">{{ busy === 'keep-' + row.id ? '正在记…' : '记下来，明天再讲一遍' }}</button>
          </div>
        </li>
      </ol>
      <p v-if="over.length" class="echo-over">
        <span><b>还有{{ over.length }}处是他们替你多说的。</b>你没说过，拍板的人却可能信了，下一轮一追问就会露馅。</span><button class="lz-link" @click="look({ who: over[0].who, line: over[0].at[0] })">看是哪一句</button>
      </p>
    </section>

    <div class="echo-cols">
      <section v-if="run.state !== 'failed'" class="lz-card echo-notes" aria-live="polite">
        <div class="lz-split">
          <h2>{{ done ? '他们是这样转述的' : '三位听众' }}</h2>
          <button v-if="done && voice && !run.recorded" class="lz-secondary" @click="play()"><component :is="speaking ? Square : Volume2" />{{ speaking ? '停下' : '听他们说' }}</button>
        </div>
        <article v-for="who in listeners" :key="who" :data-who="who" :class="{ waiting: !note(who), speaking: speaking === who }">
          <header>
            <h3>{{ names[who] }}</h3>
            <button v-if="note(who) && done && voice && !run.recorded" class="echo-say" :aria-label="(speaking === who ? '停下' : '听') + names[who] + '的转述'" @click="play(who)">
              <component :is="speaking === who ? Square : Volume2" />
            </button>
            <span v-else-if="!note(who) && run.state === 'running'" class="echo-wait"><i /><i /><i /><span class="sr-only">正在听</span></span>
          </header>
          <p v-if="note(who)">
            <button v-for="(line, i) in note(who)!.lines" :key="i" :class="{ on: sayOn(who, i), loose: done && note(who)!.over.some((o) => o.at.includes(i)) }" :disabled="!done"
              :title="line.spans.length ? '看它出自哪句原话' : '这句在你的原话里找不到出处'" @click="look({ who, line: i })">{{ line.say }}</button>
          </p>
          <template v-if="done">
            <p v-for="o in note(who)?.over" :key="o.claim" class="echo-puzzled over"><span>你没这样说过</span>{{ o.claim }}</p>
          </template>
          <p v-if="note(who)?.puzzled" class="echo-puzzled"><span>没听明白</span>{{ note(who)!.puzzled }}</p>
        </article>
      </section>

      <section v-if="run.state !== 'failed'" class="lz-card echo-talked">
        <div class="lz-split">
          <h2>{{ done ? '你当时是这样讲的' : '他们听到的' }}</h2>
          <button v-if="done && !editing && !run.recorded" class="lz-secondary" @click="edit"><PencilLine />改一句再放</button>
        </div>
        <p v-if="done" class="lz-note">{{ editing ? '哪件事丢了，就改哪一句。改动只用于这次试听，不影响面试记录。' : lit.length ? '标出的是它的出处。' : focus.row || focus.who ? '原话里找不到这件事。' : '点左边的转述或上面的事，会标出它出自哪句话。' }}</p>
        <div ref="talkBox" class="echo-lines">
          <div v-for="line in run.lines" :key="line.id" :data-who="line.who">
            <textarea v-if="editing && line.who === 'me'" v-model="drafts[line.id]" :rows="Math.min(12, Math.ceil(line.text.length / 30) + 1)" maxlength="6000" aria-label="你讲的话" />
            <p v-else><template v-for="(part, i) in pieces(line.text, spansOf(line.id))" :key="i"><mark v-if="part.on">{{ part.text }}</mark><template v-else>{{ part.text }}</template></template></p>
          </div>
        </div>
        <div v-if="editing" class="lz-row">
          <button class="lz-link" @click="discard">先不改</button>
          <button class="lz-primary" :disabled="!edits.length || !!busy" @click="again">{{ busy === 'again' ? '正在请新的听众…' : '换三位新听众，再听一遍' }}</button>
        </div>
      </section>
    </div>

    <footer v-if="done" class="echo-foot">
      <details><summary>这是怎么判断的</summary>
        <p>三位听众由模型扮演，各听一遍你的原话，彼此隔离，看不到你的简历和你写下的事。听懂没有，看他们做选择题选没选对，还要能指出依据的原话。带走没有，由另一个核对员对照转述判断，至少两位完整带到才算传到。引用在原话里找不到的，一律不算。</p>
        <p>同一段话再放一遍，个别听众的说法会有出入，所以只差一位不算变化。模型听众不等于真人，适合用来找丢掉的事，不适合预测录用结果。</p>
      </details>
      <div v-if="!run.recorded" class="lz-row">
        <button class="lz-link" @click="save"><Download />存一份文字版</button>
        <button class="lz-link" @click="remove"><Trash2 />删掉这次记录</button>
      </div>
    </footer>
  </main>
</template>
