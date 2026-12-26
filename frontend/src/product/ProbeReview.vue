<script setup lang="ts">
/** 面试官故意说错的一句、当场核对过的话、重新问到的旧地方，结束后一起摆出来。 */
import { computed, onMounted, ref, shallowRef } from 'vue';
import { api, type CheckProgress, type ReportCheck, type SessionProbes } from '../api';
import { duel } from './duel';
import { mind, type Gap } from './mind';
import { errText } from './model';
import RichText from './RichText.vue';
import LongText from './LongText.vue';
import Rerun from './Rerun.vue';
import { placeOf } from './rerun';
import { caseOf, KINDS, resultOf, tally, unsettled } from './livecheck';

const props = defineProps<{ mission: string; sid: string; probes: SessionProbes; labels: Record<string, string> }>();
// 复盘只带回有结论的几句。没跑出结论的从面试时那份进度里找，读不到就只说有结论的。
const sent = shallowRef<CheckProgress['items']>([]);
const open = computed(() => unsettled(sent.value, props.probes.checks));
onMounted(async () => {
  if (props.probes.checks) sent.value = await api.interviewChecks(props.mission, props.sid).then((r) => r.items, () => []);
});
const emit = defineEmits<{ retell: [gap: Gap]; jump: [turn: string] }>();
const busy = ref(''), issue = ref('');
const verdicts = { right: '这次说对了。这是面试里听出来的，不算再验通过。', wrong: '还是和上次一样。', unclear: '这次没判出对错，对照上面两句自己看。' };
const reasons = { right: '原因你说对了。', wrong: '你说的原因和代码对不上。', unclear: '你没说清是哪一步，对照上面的情形再看一遍。', '': '面试里没接着问原因。' };
/** 代码和情形都在那次核对的记录里。先读代码：引擎换过版本的，读的时候会重新执行，编号才对得上。 */
async function again(item: ReportCheck) {
  const board = await duel.read(item.board_id);
  const scenario = placeOf(item, (await duel.claim(item.duel_id)).parts);
  if (scenario === undefined) throw new Error('那次核对的记录变了，找不到这种情形。点“看完整记录”，从那里跑。');
  const ran = await duel.run(item.board_id, scenario, { claim: item.duel_id, part: item.part_id! });
  return { ...ran, text: ran.text + '。', code: board.code };
}
async function guessAgain(gap: Gap) {
  if (busy.value) return;
  busy.value = gap.id;
  issue.value = '';
  try {
    const session = await mind.retest(gap.id);
    location.hash = '#/mind/' + session.id;
  } catch (e) {
    issue.value = errText(e);
  } finally {
    busy.value = '';
  }
}
</script>

<template>
  <section v-if="probes.slip?.asked" class="lz-card probe-reveal" aria-labelledby="slip-title">
    <h2 id="slip-title">
      我在{{ labels[probes.slip.turn_id || ''] || '最后那一问' }}故意说错了一处{{ probes.slip.caught ? '，你指出来了' : '' }}
    </h2>
    <dl>
      <dt>我当时说</dt><dd><RichText :text="probes.slip.claim || ''" /></dd>
      <dt>实际是</dt><dd><RichText :text="probes.slip.fact || ''" /></dd>
      <dt>运行证据</dt>
      <dd>
        <RichText v-for="line in probes.slip.conditions" :key="line" :text="line" class="probe-line" />
        <RichText :text="'结果：' + probes.slip.observed" class="probe-line" />
      </dd>
      <template v-if="probes.slip.said"><dt>你当时说</dt><dd>{{ probes.slip.said }}</dd></template>
    </dl>
    <p v-if="!probes.slip.caught" class="lz-note">当场没有纠正你，这一问不扣分，也不进逐题讲评。</p>
    <div class="lz-row">
      <a class="lz-secondary probe-go" :href="'#/duel/' + probes.slip.board_id">去当场对质</a>
      <button v-if="probes.slip.turn_id" class="lz-link" @click="emit('jump', probes.slip.turn_id)">看那一问</button>
    </div>
  </section>
  <section v-if="probes.checks?.length || open.length" class="lz-card probe-reveal" aria-labelledby="check-title">
    <h2 id="check-title">当场核对</h2>
    <p class="lz-note check-lead">{{ tally(probes.checks?.length || 0, open.length) }}</p>
    <p v-for="item in open" :key="item.id" class="lz-note check-lead">没有结论的是：“{{ item.text }}”<button v-if="labels[item.turn_id]" class="lz-link" @click="emit('jump', item.turn_id)">看{{ labels[item.turn_id] }}</button></p>
    <article v-for="item in probes.checks" :key="item.id">
      <h3 :class="item.kind">{{ KINDS[item.kind] }}</h3>
      <dl>
        <dt>你当时说</dt><dd>{{ item.quote || item.text }}</dd>
        <template v-if="item.quote && item.text !== item.quote"><dt>核对的是</dt><dd><RichText :text="item.text" /></dd></template>
        <template v-if="caseOf(item)"><dt>跑的情形</dt><dd><LongText :text="caseOf(item)" name="跑的情形" /></dd></template>
        <template v-if="resultOf(item)"><dt>结果</dt><dd><LongText :text="resultOf(item)" name="结果" /></dd></template>
        <template v-if="item.said"><dt>你找的原因</dt><dd>{{ item.said }}</dd></template>
      </dl>
      <p v-if="item.basis_note" class="lz-note">{{ item.basis_note }}</p>
      <p v-if="item.altered" class="lz-note">跑的是题目里改过的那一版。</p>
      <p v-if="!item.told" class="lz-note">面试里没来得及说。</p>
      <p v-else-if="item.kind !== 'holds'" class="lz-note">{{ item.assisted && item.verdict === 'right' ? '给过提示以后，原因你说对了。' : reasons[item.verdict] }}</p>
      <Rerun v-if="item.part_id && item.when.length" ask="再跑一遍" :run="() => again(item)" />
      <div class="lz-row">
        <a class="lz-secondary probe-go" :href="'#/duel/' + item.board_id">看完整记录</a>
        <button v-if="item.turn_id && labels[item.turn_id]" class="lz-link" @click="emit('jump', item.turn_id)">看{{ labels[item.turn_id] }}</button>
      </div>
    </article>
  </section>
  <section v-if="probes.revisits.length" class="lz-card probe-reveal" aria-labelledby="revisit-title">
    <h2 id="revisit-title">这场重新问到的地方</h2>
    <p v-if="issue" class="lz-error" role="alert">{{ issue }}</p>
    <article v-for="item in probes.revisits" :key="item.gap.id">
      <dl>
        <dt>{{ item.gap.kind === 'retell' ? '你想让人记住' : '当时你以为' }}</dt><dd><RichText :text="item.gap.thought" /></dd>
        <dt>这次你说</dt><dd>{{ item.said || '没有作答' }}</dd>
        <dt>{{ item.gap.kind === 'retell' ? '上次别人听完' : '实际是' }}</dt><dd><RichText :text="item.gap.actual" /></dd>
      </dl>
      <p class="lz-note">{{ item.said ? verdicts[item.verdict] : '这次问到了，你没答就往下走了，先不判。' }}</p>
      <button v-if="item.gap.kind === 'code'" class="lz-secondary" :disabled="!!busy" @click="guessAgain(item.gap)">
        {{ busy === item.gap.id ? '正在出题…' : '去再猜一次' }}
      </button>
      <a v-else-if="item.gap.kind === 'claim' && item.gap.source.board" class="lz-secondary probe-go" :href="'#/duel/' + item.gap.source.board">去再对一次</a>
      <button v-else-if="item.gap.kind === 'retell'" class="lz-secondary" @click="emit('retell', item.gap)">去再讲一遍</button>
    </article>
  </section>
</template>

<style scoped>
.probe-reveal { margin-bottom:12px; }
.probe-reveal h2 { font-size:1.1rem; margin-bottom:10px; }
.probe-reveal article + article { border-top:1px solid var(--line); margin-top:12px; padding-top:12px; }
.probe-reveal h3 { margin:0 0 6px; font-size:1rem; font-weight:600; color:var(--lz-warning); }
.probe-reveal h3.holds { color:var(--lz-success); }
.check-lead { margin:-4px 0 12px; overflow-wrap:anywhere; }
.lz .check-lead .lz-link { display:inline; min-height:0; margin-left:8px; padding:0; font-size:inherit; }
.probe-reveal article .lz-row { margin-top:8px; }
.probe-reveal dl { display:grid; grid-template-columns:max-content minmax(0,1fr); gap:6px 14px; margin:0 0 8px; }
.probe-reveal dt { color:var(--sub); }
.probe-reveal dd { margin:0; overflow-wrap:anywhere; }
.probe-line { display:block; }
.probe-go { display:inline-flex; align-items:center; text-decoration:none; }
@media (max-width:480px) {
  .probe-reveal dl { grid-template-columns:minmax(0,1fr); gap:2px; }
  .probe-reveal dd { margin-bottom:6px; }
}
</style>
