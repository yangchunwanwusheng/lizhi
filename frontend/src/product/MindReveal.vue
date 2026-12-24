<script setup lang="ts">
/** 猜完之后。错了指出是哪一行，对了告诉他哪些话可以放心说，说不准就直说。 */
import { computed, onMounted, ref } from 'vue';
import { Check, Copy, Download, Play, RotateCcw } from 'lucide-vue-next';
import LineRun from './LineRun.vue';
import OutcomeView from './OutcomeView.vue';
import RichText from './RichText.vue';
import { mind, readSeconds, sides, speakable, type Session, type Trace } from './mind';
import { errText } from './model';

/** still是没有后端的试看页：走过的行放录好的，不记清单，也不给补丁。 */
const props = defineProps<{ session: Session; still?: boolean }>();
const emit = defineEmits<{ (e: 'update', value: Session): void; (e: 'leave'): void; (e: 'again', value: Session): void; (e: 'interview'): void }>();
const verdict = computed(() => props.session.verdict!);
const rows = computed(() => props.session.history!);
const marks = computed(() => props.session.coverage!);
const pair = computed(() => sides(verdict.value.diff || []));
const read = readSeconds(props.session.id);
/** 说不准时不替他打包票，只展示逐题对照。 */
const safe = computed(() => (verdict.value.kind === 'unclear' ? [] : speakable(marks.value.rows)));
const open = computed(() => marks.value.rows.filter((row) => row.state === 'open'));
const best = computed(() => rows.value[(verdict.value.evidence || [0])[0]]);
const traces = ref<Trace[]>([]);
const busy = ref('');
const issue = ref('');
const note = ref('');
const telling = ref(false);
const copied = ref(false);
const heading = ref<HTMLElement>();
onMounted(() => heading.value?.focus());
const title = computed(() => {
  const v = verdict.value;
  if (v.retest === 'held') return '隔了一天，这一类没再看错';
  if (v.retest === 'practised') return '这次对了，明天再来一次才算数';
  if (v.retest === 'slipped') return '同一类地方，又看错了一次';
  if (v.kind === 'gap') return `第${v.line}行，和你想的不一样`;
  if (v.kind === 'aligned' && v.slips?.length) return `大体没看错，有${v.slips.length}题和真实结果对不上`;
  if (v.kind === 'aligned') return open.value.length ? '问到的地方，你都没看错' : '你心里的这份代码，和真实的一致';
  return '这几题还说不准';
});
const markLines = (side: 'mine' | 'real') => (verdict.value.diff || []).filter((l) => l.kind === side).map((l) => l[side]!);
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
const run = (scenario: number) => act('run', async () => {
  const versions = verdict.value.kind === 'gap' ? (['real', 'mine'] as const) : (['real'] as const);
  traces.value = await Promise.all(versions.map((version) => mind.run(props.session.id, scenario, version)));
});
const resolve = (choice: 'memory' | 'code' | 'other') => act(choice, async () => {
  emit('update', await mind.resolve(props.session.id, choice, note.value));
  telling.value = false;
});
const again = (mode: 'closed' | 'open') => act('again', async () => emit('again', await mind.again(props.session.id, mode)));
const patch = computed(() => (props.session.resolution?.choice === 'code' ? props.session.resolution.patch : ''));
async function copy() {
  try {
    await navigator.clipboard.writeText(patch.value);
    copied.value = true;
    setTimeout(() => (copied.value = false), 1800);
  } catch {
    issue.value = '浏览器没有允许复制，可以改用下载。';
  }
}
function save() {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([patch.value], { type: 'text/x-diff' }));
  link.download = props.session.entry.replace(/\W+/g, '_') + '.patch';
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}
</script>

<template>
  <main class="lz-board mind-reveal" :data-kind="verdict.kind">
    <p class="lz-note">{{ session.title }} · {{ read && verdict.kind === 'gap' ? '你读了' + read + '秒，觉得看懂了。' : '' }}猜了{{ rows.length }}题，对了{{ rows.filter((r) => r.matched).length }}题</p>
    <h1 ref="heading" tabindex="-1">{{ title }}</h1>
    <p v-if="verdict.kind === 'aligned' && verdict.slips?.length" class="lz-note">对不上的是第{{ verdict.slips.map((n) => n + 1).join('、') }}题。几题连起来不像同一处误解，更像手滑，下面逐题对照里能看到。</p>
    <p v-if="issue" class="lz-error" role="alert">{{ issue }}</p>

    <template v-if="verdict.kind === 'gap'">
      <section class="lz-card mind-diff">
        <dl>
          <div><dt>你以为</dt><dd><RichText :text="verdict.belief!" /></dd></div>
          <div><dt>实际上</dt><dd><RichText :text="verdict.fact!" /></dd></div>
        </dl>
        <div class="mind-lines">
          <figure v-for="side in (['mine', 'real'] as const)" :key="side" :data-side="side">
            <figcaption>{{ side === 'mine' ? '你心里的代码' : '真实的代码' }}</figcaption>
            <pre><code v-for="(line, i) in pair[side]" :key="i" :class="{ hot: line.hot }" :data-hint="line.hint">{{ line.hint === 'absent' ? '（没有这一行）' : line.text || ' ' }}</code></pre>
          </figure>
        </div>
        <p class="lz-note">
          {{ verdict.firm ? '有' + verdict.evidence!.length + '题的选择，只有按“你以为”那一版才说得通。' : '目前只有一题指向这里，也可能是手滑。' }}<template v-if="verdict.own">对质时说错的那句话，想的也是这一处：{{ verdict.family_name }}。</template>
          <template v-if="session.skipped.length">函数上的{{ session.skipped.join('、') }}没有计入执行，它可能改变结果。</template>
        </p>
      </section>

      <section class="lz-card mind-proof">
        <div class="lz-split">
          <h2>{{ still ? '看看两版各走了哪几行' : '不信就跑一遍' }}</h2>
          <button class="lz-secondary" :disabled="!!busy" @click="run(best.scenario)">
            <component :is="traces.length ? RotateCcw : Play" />{{ still ? (traces.length ? '再放一次' : '两版一起放') : busy === 'run' ? '正在执行…' : traces.length ? '再跑一次' : '两版一起跑' }}
          </button>
        </div>
        <p v-if="best.say" class="mind-scene"><RichText :text="best.say.scene" /></p>
        <ul v-else class="mind-when"><li v-for="text in best.conditions" :key="text"><RichText :text="text" /></li></ul>
        <div class="mind-pair">
          <div data-side="mine"><h3>你说</h3><p v-if="best.say"><RichText :text="best.say.said" /></p><OutcomeView v-else-if="best.said" :value="best.said" /><p v-else>{{ best.said_text }}</p></div>
          <div data-side="real"><h3>真实结果</h3><p v-if="best.say"><RichText :text="best.say.real" /></p><OutcomeView v-else :value="best.real" /></div>
        </div>
        <details v-if="best.say" class="mind-exact"><summary>执行记录</summary>
          <p><RichText :text="best.conditions.join('，')" /></p>
          <OutcomeView :value="best.real" />
        </details>
        <div v-if="traces.length" class="mind-runs">
          <LineRun v-for="t in [...traces].reverse()" :key="t.version" :code="t.code" :lines="t.lines" :start="session.code.line"
            :tone="t.version" :mark="markLines(t.version)" :label="t.version === 'mine' ? '你心里的那一版' : '真实代码'" />
        </div>
      </section>

      <section v-if="!still" class="lz-card mind-next">
        <template v-if="!session.resolution">
          <h2>哪一边该改？</h2>
          <p class="lz-note">不一定是你错了。也可能是代码没有按你的意思写。</p>
          <div class="mind-choices">
            <button :disabled="!!busy" @click="resolve('memory')"><b>是我记错了</b><span>记进错位清单，明天换个函数再验</span></button>
            <button :disabled="!!busy" @click="resolve('code')"><b>代码该改成我以为的那样</b><span>给出补丁和改完后应有的表现</span></button>
            <button :disabled="!!busy" :aria-expanded="telling" @click="telling = !telling"><b>都不是，我是另一种想法</b><span>写下来，让它学会这种误解</span></button>
          </div>
          <form v-if="telling" class="mind-tell" @submit.prevent="resolve('other')">
            <label>你当时是怎么想的？<textarea v-model="note" rows="2" maxlength="600" required minlength="4" /></label>
            <button class="lz-primary" :disabled="!!busy || note.trim().length < 4">记下来</button>
          </form>
        </template>
        <template v-else-if="session.resolution.choice === 'memory'">
          <h2><Check />已记进错位清单</h2>
          <p>明天换一个函数，再考一次“{{ verdict.family_name }}”。隔天三次都没看错，才算站稳。</p>
        </template>
        <template v-else-if="session.resolution.choice === 'code'">
          <h2>按你的意思改</h2>
          <p class="lz-note">这份补丁只改有差异的地方，已经在下面这些情形里真实执行过。先看看改完后的表现是不是你要的，应用前再跑一遍项目自己的测试。</p>
          <pre tabindex="0"><code>{{ session.resolution.patch }}</code></pre>
          <ul class="mind-expect">
            <li v-for="(item, i) in session.resolution.expect" :key="i">
              <RichText :text="item.when.join('，')" />时：从“<RichText :text="item.now" />”变成“<RichText :text="item.then" />”
            </li>
          </ul>
          <div class="lz-row">
            <button class="lz-primary" @click="copy"><component :is="copied ? Check : Copy" />{{ copied ? '已复制' : '复制补丁' }}</button>
            <button class="lz-secondary" @click="save"><Download />下载</button>
            <button class="lz-link" :disabled="!!busy" @click="resolve('memory')">不改代码了，是我记错了</button>
          </div>
        </template>
        <template v-else>
          <h2><Check />记下了</h2>
          <p>“{{ session.resolution.note }}”</p>
          <div class="lz-row"><button class="lz-link" :disabled="!!busy" @click="resolve('memory')">想了想，还是我记错了</button></div>
        </template>
      </section>
    </template>

    <section v-if="verdict.kind === 'unclear'" class="lz-card">
      <h2>为什么说不准</h2>
      <p>你的选择和真实结果有出入，但凑不成任何一种完整的理解。可能是没看懂题，也可能是还没收录的想法。</p>
      <template v-if="verdict.rivals.length">
        <h3>最接近的几种</h3>
        <ul class="mind-list"><li v-for="r in verdict.rivals" :key="r.belief"><b>第{{ r.line }}行</b><span><RichText :text="r.belief" />。实际上，<RichText :text="r.fact" /></span></li></ul>
      </template>
      <div class="lz-row"><button class="lz-primary" :disabled="!!busy" @click="again('open')"><RotateCcw />看着代码再猜一次</button></div>
    </section>

    <section v-if="safe.length" class="lz-card mind-safe">
      <div>
        <h2>{{ verdict.kind === 'aligned' ? '这些话，面试时可以放心说' : '这些地方你没看错' }}</h2>
        <p class="lz-note">每一句后面都有一道你有把握答对的题，结果来自真实执行。</p>
      </div>
      <ul class="mind-list">
        <li v-for="m in safe" :key="m.fact"><b>第{{ m.line }}行</b><RichText :text="m.fact" /><small>第{{ m.proof.map((n) => n + 1).join('、') }}题</small></li>
      </ul>
      <details v-if="open.length" :open="verdict.kind === 'aligned'"><summary>还没问到的{{ open.length }}处，先别说得太满</summary>
        <ul class="mind-list"><li v-for="m in open" :key="m.belief"><b>第{{ m.line }}行</b><RichText :text="m.fact" /></li></ul>
      </details>
    </section>

    <details class="lz-card mind-history">
      <summary>逐题对照</summary>
      <ol>
        <li v-for="(row, i) in rows" :key="i" :class="{ off: !row.matched }">
          <p><RichText :text="row.say?.scene || row.conditions.join('，')" /></p>
          <p>你说：<RichText :text="row.say?.said || row.said_text" /><small v-if="!row.sure"> 没把握</small><small v-if="row.peeked"> 看过代码</small></p>
          <p v-if="!row.matched">实际：<RichText :text="row.say?.real || row.real_text" /></p>
        </li>
      </ol>
    </details>

    <div class="lz-row mind-foot">
      <button class="lz-primary" @click="emit('leave')">换一个函数</button>
      <button v-if="session.mission_id" class="lz-secondary" @click="emit('interview')">带着它去面试</button>
      <button v-if="session.mode === 'open' && verdict.kind === 'aligned' && !session.retest_of" class="lz-link" :disabled="!!busy" @click="again('closed')">盖住代码再猜一次</button>
    </div>
    <slot />
  </main>
</template>
