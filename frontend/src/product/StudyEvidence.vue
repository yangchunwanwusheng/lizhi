<script setup lang="ts">
/** 证据与记录里的原始依据：每一问凭什么问、练过什么、简历怎么写稳。每段最多展开一层。 */
import { lineLabel } from './lineLabel';
import { computed, ref } from 'vue'
import { api, type ReferenceCard, type StudioReport } from '../api'
import { errText } from './model'
import CodeTabs from './CodeTabs.vue'
import DeliveryComparison from './DeliveryComparison.vue'

const props = defineProps<{ report: StudioReport; sid: string; labels: Record<string, string> }>()
const emit = defineEmits<{ jump: [turn: string] }>()
const references = ref<ReferenceCard[]>([])
const selected = ref('')
const failure = ref('')
const loading = ref(false)
const current = computed(() => references.value.find(c => c.id === selected.value))
const reading = computed(() => props.report.session_readings?.[props.sid])
const evidence = computed(() => reading.value?.evidence || {})
const cited = computed(() => Array.from(new Map(Object.values(evidence.value).flatMap(row => row.code)
  .map(code => [[code.version, code.path, code.line, code.excerpt].join('|'), code])).values()))
const timeline = computed(() => props.report.interview_timelines.find(entry => entry.session_id === props.sid))
const original = computed(() => props.report.turns.filter(row => row.session_id === props.sid && row.answer_position))
const ledger = computed(() => [
  ...props.report.interview_review.turns.flatMap(row => row.attempts.map(a => ({ ...a, turn_id: row.turn_id }))),
  ...props.report.interview_review.other_attempts.map(a => ({ ...a, turn_id: '' })),
])
const sourceNames: Record<string, string> = { reply: '本轮回答', job: '岗位', cv: '本场分工', run: '执行回执', src: '题面源码', task: '题意' }
const assistance: Record<string, string> = { applied: '采纳提案', advice: '仅有建议', none: '未使用协助' }
function sourceName(key: string) {
  if (key.startsWith('code')) return '代码片段'
  if (/^h[0-9]+$/.test(key)) return '历史原答'
  return sourceNames[key] || '本场材料'
}
const about = (turn: { turn_id: string; stage_title?: string }) => evidence.value[turn.turn_id]?.project?.name || turn.stage_title || ''
// 整场只聊一个项目时，每行都写同一个名字没有用处。
const varied = computed(() => new Set(original.value.map(about)).size > 1)
const visibleTrail = ref(8)
const visibleRuns = ref(6)
const tracks = computed(() => Object.values(props.report.bora?.skill_tracks || {}).filter(s => s.status !== 'unobserved'))
const drafts = computed(() => reading.value?.claims || [])
const copies = ref<Record<number, string>>({})
const copyMessage = ref('')
const quoted = computed(() => cited.value.slice(0, 6).map(s => ({
  label: [s.path.split('/').at(-1), lineLabel(s.line)].filter(Boolean).join(' · '), text: s.excerpt, note: s.path + ' · 版本 ' + s.version.slice(0, 10),
})))
const phases: Record<string, string> = { independent: '首次独立复测', guided: '已获得帮助', retest_practice: '复测题练习', practice: '普通练习' }
async function loadCards() {
  if (references.value.length || loading.value) return
  loading.value = true
  failure.value = ''
  try {
    const data = await api.listReferenceCards()
    references.value = data.cards
    const topic = reading.value?.cards[0]?.topic
    const match = topic === 'retrieval' ? 'ref-openjiuwen-codesearch-opaque'
      : ['server', 'page', 'recovery'].includes(topic || '') ? 'ref-transactional-outbox'
      : topic === 'artifact' ? 'ref-openjiuwen-core-workflow' : undefined
    selected.value = (data.cards.find(card => card.id === match) ||
      data.cards.find(card => card.skill_id === tracks.value[0]?.skill_id) || data.cards[0])?.id || ''
  } catch (error) { failure.value = errText(error) }
  finally { loading.value = false }
}
async function copyLine(text: string) {
  try { await navigator.clipboard.writeText(text); copyMessage.value = '已经复制，请核对后使用。' }
  catch { copyMessage.value = '复制被浏览器阻止，请在草稿里选中文字。' }
}
</script>
<template>
  <div v-if="timeline" class="evidence-study">
    <section v-if="original.length" class="lz-card" aria-labelledby="basis-title">
      <h2 id="basis-title">每一问的依据</h2>
      <p class="lz-note">面试官为什么这样问，当时看了你哪份材料。</p>
      <details v-for="turn in original.slice(0, visibleTrail)" :key="turn.turn_id" class="trace">
        <summary><b>{{ labels[turn.turn_id] }}</b><span>{{ turn.question.replaceAll('`', '') }}</span><small v-if="varied">{{ about(turn) }}</small></summary>
        <div class="trail">
          <section v-if="turn.decision?.reason"><b>为什么接着问</b><p>{{ turn.decision.reason }}</p></section>
          <section><b>你的回答</b><p>{{ turn.answer }}</p>
            <button class="lz-link" @click="emit('jump', turn.turn_id)">回看这一问</button>
          </section>
          <template v-for="path in evidence[turn.turn_id] ? [evidence[turn.turn_id]] : []" :key="turn.turn_id">
            <section v-if="path.objective">
              <b>{{ path.objective.label }} · {{ ({ priority: '本人指定', role:'投递岗位', jd:'招聘原句' } as Record<string,string>)[path.objective.source] }}</b>
              <p>{{ path.objective.quote }}</p>
              <small v-if="path.objective.start != null">自原文第{{ path.objective.start + 1 }}字起</small>
            </section>
            <section v-if="path.project">
              <b>档案第{{ path.project.position + 1 }}项 · {{ path.project.name }}</b>
              <p v-if="path.project.ownership === 'excluded'">本场已跳过这个方向。</p>
              <p v-else-if="path.project.ownership === 'teammate'">这部分由队友负责。</p>
              <p v-else>{{ path.project.corrected ? '已更正 · ' : '' }}{{ path.project.duty || '无本人确认的项目分工' }}</p>
            </section>
            <section v-if="path.history.length">
              <b>对照过的原话</b>
              <button v-for="prior in path.history" :key="prior.turn_id" class="lz-link" @click="emit('jump', prior.turn_id)">第{{ prior.position }}问</button>
            </section>
            <section v-for="piece in path.code" :key="piece.path + ':' + piece.line">
              <b>引用的实现 · {{ [piece.path, lineLabel(piece.line)].filter(Boolean).join(' · ') }}</b>
              <pre tabindex="0">{{ piece.excerpt }}</pre><small>版本 {{ piece.version }}</small>
            </section>
            <section v-if="path.receipt">
              <b>同版运行 · {{ path.receipt.passed_count }}/{{ path.receipt.total_count }}通过</b>
              <p>{{ assistance[path.receipt.help_kind] || '协助情况见原始回执' }}</p>
              <small>版本 {{ path.receipt.task_version }} · 范围 {{ path.receipt.case_scope_id }} · 运行 {{ path.receipt.run_id }}</small>
            </section>
          </template>
          <small v-if="turn.decision?.context_summary">
            备了{{ turn.decision.context_summary.available?.length || 0 }}份材料 ·
            用到 {{ [...new Set(turn.decision.context_summary.cited?.map(sourceName))].join('、') || '无' }} ·
            现查了{{ turn.decision.context_summary.tool_calls || 0 }}次
          </small>
        </div>
      </details>
      <button class="lz-link" v-if="original.length > visibleTrail" @click="visibleTrail += 12">再看{{ Math.min(12, original.length - visibleTrail) }}问</button>
    </section>
    <section v-if="reading?.control_history?.length || tracks.length || ledger.length || drafts.length" class="lz-card" aria-labelledby="more-title">
      <h2 id="more-title">更多记录</h2>
      <details v-if="reading?.control_history?.length">
        <summary><span>现场操作与原话</span><small>{{ reading.control_history.length }}次，不计作答</small></summary>
        <article v-for="event in reading.control_history" :key="event.turn_id">
          <b>{{ event.label }}</b>
          <p v-if="event.original">当时说的话 · {{ event.original }}</p>
          <p v-if="event.reply" class="lz-note">面试官回应 · {{ event.reply }}</p>
        </article>
      </details>
      <details v-if="tracks.length || ledger.length">
        <summary><span>这份投递练过什么</span><small>{{ ledger.length ? ledger.length + '次提交' : tracks.length + '个方向有依据' }}</small></summary>
        <p class="lz-note">重做和接受帮助可用于练习。只有未接触、无帮助的首次有效复测才计入独立记录。</p>
        <article v-if="tracks.length && report.bora.selected">
          <b>下一步 · {{ report.bora.selected.title }}</b>
          <p>建议用时{{ report.bora.selected.minutes }}分钟。{{ report.bora.selected.reason }}</p>
        </article>
        <article v-for="s in tracks" :key="s.skill_id">
          <b>{{ s.label }}</b>
          <p>独立复测通过 {{ s.clean_correct }}/{{ s.clean_correct + s.clean_incorrect }} · 非独立记录 {{ s.contaminated_count }}</p>
        </article>
        <p v-if="report.interview_review.other_attempts.length">其他独立练习与未关联原题的提交 · {{ report.interview_review.other_attempts.length }}次</p>
        <article v-for="attempt in ledger.slice(0, visibleRuns)" :key="attempt.id">
          <b>{{ attempt.title || attempt.task_id || '练习提交' }}</b>
          <p>{{ phases[attempt.review_phase] }} · {{ attempt.execution !== 'completed' ? '未完成' : attempt.passed ? '通过' : '未通过' }}<template v-if="attempt.total_count"> · 通过 {{ attempt.passed_count }}/{{ attempt.total_count }} · 文字建议 {{ attempt.provided_advice ?? 0 }} · 采纳 {{ attempt.applied_proposals ?? 0 }}/{{ attempt.provided_proposals ?? 0 }}份提案</template></p>
          <template v-if="attempt.run_id">
            <p class="lz-note">{{ attempt.feedback }}</p>
            <small>{{ attempt.counts_for_growth === false ? '仅保留历史' : attempt.counts_for_growth === true ? '计入本次成长统计' : '以原记录为准' }} · 运行 {{ attempt.run_id }} · 版本 {{ attempt.task_version || '未记录' }} · 范围 {{ attempt.case_scope_id || '未记录' }}</small>
          </template>
          <button v-if="original.some(t => t.turn_id === attempt.turn_id)" class="lz-link" @click="emit('jump', attempt.turn_id)">查看对应回答</button>
        </article>
        <button v-if="ledger.length > visibleRuns" class="lz-link" @click="visibleRuns += 10">查看更多练习记录</button>
      </details>
      <details v-if="drafts.length">
        <summary><span>核对简历表述</span><small>{{ drafts.length }}个项目</small></summary>
        <article v-for="item in drafts" :key="item.position">
          <b>{{ item.name }}</b><p>分工原话 · {{ item.duty }}</p>
          <p v-if="item.conservative">保守写法 · {{ item.conservative }}</p>
          <p v-else>写一句你实际完成的工作。</p>
          <small v-if="item.gaps.length">{{ item.gaps.join('。') }}</small>
          <div v-if="copies[item.position] === undefined" class="lz-row">
            <button v-if="item.conservative" class="lz-link" @click="copyLine(item.conservative)">复制保守写法</button>
            <button class="lz-link" @click="copies[item.position]=item.conservative">另拟一版</button>
          </div>
          <template v-else>
            <label>临时草稿 · 不修改原档案<textarea v-model="copies[item.position]" rows="3" /></label>
            <div class="lz-row">
              <button class="lz-secondary" @click="copyLine(copies[item.position])">复制草稿</button>
              <button class="lz-link" @click="delete copies[item.position]">放弃草稿</button>
            </div>
          </template>
        </article>
        <p v-if="copyMessage" role="status">{{ copyMessage }}</p>
      </details>
    </section>
    <section class="lz-card other-way" aria-labelledby="other-title">
      <div class="lz-split">
        <div>
          <h2 id="other-title">看另一种实现</h2>
          <p class="lz-note">拿一段教学代码，和本场引用过的代码对照着看。</p>
        </div>
        <button v-if="!current" class="lz-secondary" :disabled="loading" @click="loadCards">{{ loading ? '正在读取…' : '打开源码对照' }}</button>
      </div>
      <p v-if="failure" class="lz-error" role="alert">{{ failure }}</p>
      <template v-if="current">
        <label>对照方向
          <select v-model="selected"><option v-for="card in references" :value="card.id" :key="card.id">{{ card.title }}</option></select>
        </label>
        <p>{{ current.design_question }}</p>
        <div class="two-ways">
          <div v-if="quoted.length">
            <h3>本场引用过的实现 · {{ cited.length }}处</h3>
            <CodeTabs :pieces="quoted" name="本场引用过的实现" />
          </div>
          <div>
            <h3>教学实现</h3>
            <pre tabindex="0">{{ current.excerpt }}</pre>
            <p v-for="item in current.tradeoffs" :key="item">{{ item }}</p>
            <a v-if="current.reference_url" class="lz-link" :href="current.reference_url" target="_blank" rel="noopener noreferrer">对照阅读 · {{ current.project.split(' · ').at(-1) }}</a>
            <small>{{ [current.path, lineLabel(current.line_start, current.line_end), current.license, 'SHA-256 ' + current.commit].filter(Boolean).join(' · ') }}</small>
          </div>
        </div>
        <DeliveryComparison v-if="current.id === 'ref-transactional-outbox'" />
      </template>
    </section>
  </div>
</template>
<style scoped>
.evidence-study { display: grid; gap: 14px; min-width: 0; overflow-wrap: anywhere; }
.lz .evidence-study h2 { margin: 0; font-size: 18px; }
.lz .evidence-study h3 { font-size: 14px; }
.evidence-study p { margin: 5px 0; }
.evidence-study small { color: var(--sub); }
.evidence-study details { margin: 0; border-top: 1px solid var(--line); font-size: 14px; }
.evidence-study :is(h2, .lz-note) + details { margin-top: 10px; }
.evidence-study summary { display: flex; align-items: center; gap: 12px; min-height: 46px; cursor: pointer; list-style: none; }
.evidence-study summary::-webkit-details-marker { display: none; }
.evidence-study summary::after { content: ''; flex: none; width: 7px; height: 7px; margin: 0 4px 4px 0; border: solid var(--sub); border-width: 0 1.5px 1.5px 0; rotate: 45deg; }
.evidence-study [open] > summary::after { margin-bottom: -4px; rotate: 225deg; }
.evidence-study summary b { flex: none; min-width: 48px; }
.evidence-study summary span { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.evidence-study summary small { flex: none; max-width: 34%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.trail { display: grid; gap: 12px; margin: 4px 0 16px 6px; padding-left: 15px; border-left: 2px solid var(--line); }
.trail section { position: relative; min-width: 0; }
.trail section::before { content: ''; position: absolute; top: .55em; left: -20px; width: 8px; height: 8px; border-radius: 50%; background: var(--lz-accent); }
.trail .lz-link { min-height: 32px; }
.trail pre { padding: 10px; background: var(--lz-tint); }
.evidence-study article { padding: 10px 0; }
.evidence-study article + article { border-top: 1px solid var(--line); }
.evidence-study [open] > :last-child { margin-bottom: 12px; }
.other-way label { margin: 14px 0 10px; max-width: 420px; }
.two-ways { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 340px), 1fr)); gap: 18px; margin-top: 12px; }
.two-ways > div { min-width: 0; }
.two-ways pre { max-height: 320px; overflow: auto; white-space: pre-wrap; }
@media (max-width: 640px) {
  .trace summary { flex-wrap: wrap; gap: 0 10px; padding-block: 8px; }
  .trace summary span { flex: 1 0 100%; order: 1; white-space: normal; display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; line-clamp: 2; }
  .trace summary b { flex: 1; }
  .trace summary small { max-width: 60%; }
}
</style>
