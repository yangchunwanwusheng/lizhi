<script setup lang="ts">
/** 看一场完整的面试：录下来的原话，面试官每一步为什么这样做，面完怎么复盘、下一场怎么改。没有密钥也能看。 */
import { computed, nextTick, ref } from 'vue';
import { ArrowRight } from 'lucide-vue-next';
import HabitCard from './HabitCard.vue';
import { caseOf, KINDS, resultOf } from './livecheck';
import { post } from './model';
import Rerun from './Rerun.vue';
import { CASES, type Ran } from './rerun';
import { asked, dayOf, FLAWS, GRADES, lasted, modelNames, placesOf, scenesOf, type SampleRecord } from './sample';
import record from './sampleInterview.json';
import SampleTalk from './SampleTalk.vue';
import TryoutCard from './TryoutCard.vue';
import type { Approach, Tryout } from './approach';

/** still是没有后端的试看页，跑不了代码。 */
defineProps<{ still?: boolean }>();
defineEmits<{ start: [] }>();
const sample = record as unknown as SampleRecord;
const [first, second] = sample.sessions;
const scenes = scenesOf(first, FLAWS[0]), later = second && scenesOf(second, FLAWS[1]);
const places = placesOf(scenes);
const learned = computed(() => first.learning.trying.length > 0);
/** 第一句能亲手再跑一遍：代码是固定的那一段，不用登录，也不用模型。 */
const again = (id: string) => post<Ran>('/api/sample/rerun', { case: id });
const here = ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname) ? '在你的电脑上再跑一遍' : '再跑一遍';
let runner: InstanceType<typeof Rerun> | undefined;
function rerun() {
  go('sample-rerun');
  void runner?.start();
}
const orders = new Map(scenes.flatMap((scene) => scene.lines).map((line) => [line.id, line.order]));

/** 点一次到下一处。看过的那处亮一下，读屏时焦点也跟过去。 */
const active = ref(''), seen: Record<string, number> = {};
const calm = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
function go(id: string) {
  active.value = id;
  void nextTick(() => {
    const target = document.getElementById(id);
    if (!target) return;
    // 隔得远就直接到，不让人看着页面一路滚。
    const far = Math.abs(target.getBoundingClientRect().top) > innerHeight * 2;
    target.scrollIntoView({ block: target.matches('li') ? 'center' : 'start', behavior: far || calm() ? 'instant' : 'smooth' });
    target.focus({ preventScroll: true });
  });
}
function visit(place: string, lines: string[]) {
  seen[place] = ((seen[place] ?? -1) + 1) % lines.length;
  go('a-' + lines[seen[place]]);
}
</script>

<template>
  <main class="lz-board sample-page">
    <header>
      <h1>看一场完整的面试</h1>
      <p>
        {{ dayOf(sample.recorded) }}录下来的，接的是真实模型{{ modelNames(sample.models) }}。候选人和项目都是虚构的，他的话由AI照事先写好的要点代答，不是真人。面试官的话是当场生成的，没有脚本。两边的话一个字没改。
      </p>
      <dl>
        <div><dt>应聘</dt><dd>{{ sample.role }}</dd></div>
        <div><dt>项目</dt><dd>{{ sample.project.name }}</dd></div>
        <div><dt>聊了</dt><dd>{{ lasted(first.seconds) }}，{{ asked(first) }}问</dd></div>
      </dl>
    </header>

    <p class="lead">想先看哪一处，点一下就到。旁边的小字写着面试官为什么这样说。</p>
    <nav class="places" aria-label="这场里值得看的地方">
      <button v-for="spot in places" :key="spot.place" @click="visit(spot.place, spot.lines)">
        {{ spot.name }}<small v-if="spot.lines.length > 1" :title="'共' + spot.lines.length + '处，再点到下一处'"><span class="sr-only">共</span>{{ spot.lines.length }}<span class="sr-only">处</span></small>
      </button>
      <button v-if="learned" @click="go('sample-learned')">面完，学换个问法</button>
    </nav>

    <SampleTalk :scenes="scenes" prefix="a-" :active="active" :rerun="still ? undefined : first.checks[0]?.quote" @rerun="rerun" />

    <section class="lz-card after" aria-labelledby="sample-review">
      <h2 id="sample-review">面完，他看到的复盘</h2>
      <p class="headline">{{ first.review.conclusion.headline }}</p>
      <p>{{ first.review.conclusion.basis }}</p>
      <article v-for="gap in first.review.gaps" :key="gap.turn_id" class="gap">
        <h3>先补这处：{{ gap.question }}</h3>
        <dl>
          <dt>你说的是</dt><dd>“{{ gap.quote }}”</dd>
          <dt>缺什么</dt><dd>{{ gap.note }}</dd>
          <template v-if="gap.practice"><dt>今晚做</dt><dd>{{ gap.practice }}</dd></template>
        </dl>
        <button class="lz-link" @click="go('a-' + gap.turn_id)">回到{{ gap.label }}</button>
      </article>
      <template v-if="first.checks.length">
        <h3>你说的话里，有{{ first.checks.length }}句拿去真跑了一遍</h3>
        <ul class="ran">
          <li v-for="(check, i) in first.checks" :key="check.id">
            <b :class="check.kind">{{ KINDS[check.kind] }}</b>
            <p>“{{ check.quote || check.text }}”</p>
            <p v-if="check.outcome || check.observed">{{ caseOf({ scene: check.scene || '', when: check.when || [] }) }}，{{ resultOf({ outcome: check.outcome || '', observed: check.observed || '' }) }}。</p>
            <button v-if="orders.get(check.turn_id || '')" class="lz-link" @click="go('a-' + check.turn_id)">回到第{{ orders.get(check.turn_id || '') }}问</button>
            <p v-if="!i && still" class="lz-note">装到自己电脑上，可以亲手再跑一遍。</p>
            <div v-else-if="!i" id="sample-rerun" role="group" aria-label="亲手再跑一遍" tabindex="-1">
              <Rerun :ref="(el) => { runner = (el as InstanceType<typeof Rerun> | null) || undefined; }" :ask="here" :run="again" :cases="CASES">
                <p>这一步不用模型，没有密钥也能跑。函数还是他那一个，先跑他当时那种情形，再换两种比比看。</p>
              </Rerun>
            </div>
          </li>
        </ul>
      </template>
      <details>
        <summary>每一问评成什么</summary>
        <ul class="graded">
          <li v-for="row in first.review.turns" :key="row.turn_id">
            <button class="lz-link" @click="go('a-' + row.turn_id)">{{ row.label }}</button>
            <div><b :class="row.grade">{{ GRADES[row.grade] || row.grade }}</b><i v-if="row.assisted">提示后答出</i><p>{{ row.note }}</p></div>
          </li>
        </ul>
      </details>
    </section>

    <section v-if="learned" id="sample-learned" class="lz-card after" aria-labelledby="sample-habits" tabindex="-1">
      <h2 id="sample-habits">下一场，换个问法试试</h2>
      <p>面完以后，面试官自己重看这一场，想几种改法，拿这场的几个时刻各问一遍，由另一个看不到出处的评委来比。没变差的才留下，而且先试一场，留不留由他定。</p>
      <HabitCard v-for="habit in first.learning.trying" :key="habit.line" :item="(habit as Approach)" still open />
      <details v-if="first.learning.dropped.length">
        <summary>另外{{ first.learning.dropped.length }}种没有留下</summary>
        <ul class="dropped"><li v-for="row in first.learning.dropped" :key="row.line">{{ row.line }}<small v-if="row.why">{{ row.why }}</small></li></ul>
      </details>
    </section>

    <template v-if="second && later">
      <p class="lead">隔几分钟又面了一场，{{ lasted(second.seconds) }}，{{ asked(second) }}问。新旧两种问法轮着用，面完他看到的是这样。</p>
      <TryoutCard v-if="second.learning.tryout" :tryout="(second.learning.tryout as Tryout)" class="after" />
      <details class="lz-card after again">
        <summary>看第二场的对话</summary>
        <SampleTalk :scenes="later" prefix="b-" :active="active" />
      </details>
    </template>

    <footer>
      <p>换成你的简历和代码，它会追着你的项目问。</p>
      <slot><button class="lz-primary" @click="$emit('start')">我也来面一场<ArrowRight aria-hidden="true" /></button></slot>
    </footer>
  </main>
</template>

<style scoped>
.lz .sample-page { max-width: 1060px; }
.sample-page header h1 { margin: 0 0 10px; }
.sample-page header p { max-width: 720px; margin: 0; color: var(--lz-ink-2); line-height: 1.75; text-wrap: pretty; }
.sample-page header dl { display: flex; flex-wrap: wrap; gap: 6px 28px; margin: 16px 0 0; font-size: 14px; }
.sample-page header dl div { display: flex; gap: 8px; }
.sample-page dt { color: var(--lz-sub); white-space: nowrap; }
.sample-page dd { margin: 0; overflow-wrap: anywhere; }
.lead { margin: 26px 0 10px; color: var(--lz-sub); font-size: 14px; }
.places { position: sticky; top: 12px; z-index: 2; display: flex; justify-content: space-between; gap: 2px; margin: 0 -8px 32px; padding: 6px; border: var(--lz-glass-edge); border-radius: 22px; background: var(--lz-menu); box-shadow: var(--lz-glass-shadow); backdrop-filter: blur(20px); }
.places button { flex: 0 0 auto; min-height: 38px; padding: 0 10px; border-radius: 16px; color: var(--lz-ink-2); font-size: 14px; }
.places button:hover { background: var(--lz-sky); color: var(--lz-accent); }
.places small { margin-left: 6px; padding: 0 6px; border-radius: 8px; background: var(--lz-tint); color: var(--lz-sub); font-size: 12px; line-height: 18px; }
.after { margin-top: 30px; overflow-wrap: anywhere; scroll-margin-top: 90px; }
.lead + .after { margin-top: 0; }
.after ~ .lead { margin-top: 34px; }
.after > p { max-width: 720px; margin: 6px 0 0; line-height: 1.7; text-wrap: pretty; }
.after .headline { margin-top: 0; font-size: 20px; font-weight: 600; }
.lz .after h3 { margin: 20px 0 8px; font-size: 16px; line-height: 1.6; }
.gap { margin-top: 16px; padding-top: 2px; border-top: 1px solid var(--lz-line); }
.gap dl { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 6px 14px; margin: 0 0 8px; font-size: 15px; line-height: 1.65; }
.after :deep(.habit) { margin-top: 16px; }
.after ul { display: grid; gap: 12px; margin: 0; padding: 0; list-style: none; font-size: 15px; line-height: 1.65; }
.after li p { margin: 0; }
.ran li { padding-left: 14px; border-left: 3px solid var(--lz-line); }
.ran b { color: var(--lz-warning); font-size: 14px; font-weight: 600; }
.ran b.holds { color: var(--lz-success); }
/* 跳过来时，上面那句原话也要看得到。 */
#sample-rerun { scroll-margin-top: 240px; outline: none; }
.after details { margin-top: 18px; }
.after summary { cursor: pointer; }
.graded { margin-top: 12px !important; }
.graded li { display: grid; grid-template-columns: 78px minmax(0, 1fr); gap: 0 10px; align-items: baseline; }
.graded p { color: var(--lz-sub); font-size: 14px; }
.lz .graded .lz-link { justify-self: start; min-height: 28px; font-size: 14px; }
.graded b { font-size: 14px; font-weight: 600; color: var(--lz-warning); }
.graded b.clear { color: var(--lz-success); }
.graded i { margin-left: 10px; padding: 0 8px; border-radius: 8px; background: var(--lz-sky); color: var(--lz-accent); font-size: 13px; font-style: normal; }
.dropped { margin-top: 10px !important; }
.dropped small { display: block; color: var(--lz-sub); font-size: 13px; }
.again[open] > summary { margin-bottom: 22px; }
.sample-page footer { display: grid; justify-items: center; gap: 14px; margin: 44px 0 12px; text-align: center; }
.sample-page footer p { margin: 0; font-size: 17px; }
.sample-page footer button { min-height: 46px; padding: 0 26px; }
@media (max-width: 1040px) {
  .places { justify-content: flex-start; overflow-x: auto; scrollbar-width: none; }
}
@media (max-width: 800px) {
  .lead { margin-top: 20px; }
  .gap dl { grid-template-columns: minmax(0, 1fr); gap: 0; }
  .gap dd { margin-bottom: 6px; }
}
</style>
