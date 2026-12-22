<script setup lang="ts">
import { lineLabel } from './lineLabel';
import { computed, ref } from 'vue'
import { api, type ReferenceCard, type StudioReport } from '../api'
import { errText } from './model'
import DeliveryComparison from './DeliveryComparison.vue'

const props = defineProps<{ report: StudioReport; sid: string }>()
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
const labels: Record<string, string> = { reply: '本轮回答', job: '岗位', cv: '本场分工', run: '执行回执', src: '题面源码', task: '题意' }
const assistance: Record<string, string> = { applied: '采纳提案', advice: '仅有建议', none: '未使用协助' }
function sourceName(key: string) {
  if (key.startsWith('code')) return '代码片段'
  if (/^h[0-9]+$/.test(key)) return '历史原答'
  return labels[key] || '本场材料'
}
const visibleTrail = ref(8)
const visibleRuns = ref(6)
const tracks = computed(() => Object.values(props.report.bora?.skill_tracks || {}).filter(s => s.status !== 'unobserved'))
const drafts = computed(() => reading.value?.claims || [])
const copies = ref<Record<number, string>>({})
const copyMessage = ref('')
async function loadCards(event: Event) {
  if (!(event.target as HTMLDetailsElement).open || references.value.length || loading.value) return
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
  <section v-if="timeline" class="lz-card evidence-study">
    <h2>依据与练习记录</h2>
    <details>
      <summary>回到原话和判断依据 · {{ original.length }}次作答</summary>
      <article v-for="turn in original.slice(0, visibleTrail)" :key="turn.turn_id">
        <button class="lz-link" @click="emit('jump', turn.turn_id)">第{{ turn.answer_position }}问 · {{ turn.stage_title }}</button>
        <p>{{ turn.question }}</p>
        <p v-if="turn.decision?.reason">{{ turn.decision.reason }}</p>
        <details v-if="evidence[turn.turn_id]" class="trace">
          <summary>看依据 · {{ evidence[turn.turn_id].project?.name || '岗位情境' }}</summary>
          <div v-for="path in [evidence[turn.turn_id]]" :key="turn.turn_id" class="trail">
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
            <section>
              <b>本次回答</b><p>{{ turn.answer }}</p>
              <button v-for="prior in path.history" :key="prior.turn_id" class="lz-link" @click="emit('jump',prior.turn_id)">对照第{{ prior.position }}问原话</button>
            </section>
            <section v-for="piece in path.code" :key="piece.path + ':' + piece.line">
              <b>引用的实现 · {{ [piece.path, lineLabel(piece.line)].filter(Boolean).join(' · ') }}</b>
              <pre>{{ piece.excerpt }}</pre><small>冻结版本 {{ piece.version }}</small>
            </section>
            <section v-if="path.receipt">
              <b>同版运行 · {{ path.receipt.passed_count }}/{{ path.receipt.total_count }}通过</b>
              <p>{{ assistance[path.receipt.help_kind] || '协助情况见原始回执' }}</p>
              <small>版本 {{ path.receipt.task_version }} · 范围 {{ path.receipt.case_scope_id }} · 运行 {{ path.receipt.run_id }}</small>
            </section>
            <small v-if="turn.decision?.context_summary">
              供选 {{ turn.decision.context_summary.available?.length || 0 }}份 ·
              引用 {{ [...new Set(turn.decision.context_summary.cited?.map(sourceName))].join('、') || '无' }} ·
              取证工具调用 {{ turn.decision.context_summary.tool_calls || 0 }}次
            </small>
          </div>
        </details>
      </article>
      <button class="lz-link" v-if="original.length > visibleTrail" @click="visibleTrail += 12">继续查看问答依据</button>
      <p v-if="!original.length">本场未提交有效回答。</p>
    </details>
    <details v-if="reading?.control_history?.length">
      <summary>现场操作与原话 · {{ reading.control_history.length }}次，不计作答</summary>
      <article v-for="event in reading.control_history" :key="event.turn_id">
        <strong>{{ event.label }}</strong>
        <p v-if="event.original">当时说的话 · {{ event.original }}</p>
        <p v-if="event.reply" class="lz-note">面试官回应 · {{ event.reply }}</p>
      </article>
    </details>
    <details>
      <summary>投递成长记录 · {{ tracks.length }}个方向有依据</summary>
      <p class="lz-note">重做和接受帮助可用于练习。只有未接触、无帮助的首次有效复测才计入独立记录。</p>
      <p v-if="!tracks.length">还没有练习记录。</p>
      <article v-if="tracks.length && report.bora.selected">
        <b>下一步 · {{ report.bora.selected.title }}</b>
        <p>建议用时{{ report.bora.selected.minutes }}分钟</p>
        <details><summary>为什么建议练这项</summary><p>{{ report.bora.selected.reason }}</p>
          <small>策略版本 {{ report.bora.policy_version }}</small>
        </details>
      </article>
      <article v-for="s in tracks" :key="s.skill_id">
        <strong>{{ s.label }}</strong>
        <p>独立复测通过 {{ s.clean_correct }}/{{ s.clean_correct + s.clean_incorrect }} · 非独立记录 {{ s.contaminated_count }}</p>
      </article>
      <p v-if="report.interview_review.other_attempts.length">其他独立练习与未关联原题的提交 · {{ report.interview_review.other_attempts.length }}次</p>
      <article v-for="attempt in ledger.slice(0, visibleRuns)" :key="attempt.id">
        <b>{{ attempt.title || attempt.task_id || '练习提交' }}</b>
        <p>{{ ({ independent:'首次独立复测', guided:'已获得帮助', retest_practice:'复测题练习', practice:'普通练习' })[attempt.review_phase] }} · {{ attempt.execution !== 'completed' ? '未完成' : attempt.passed ? '通过' : '未通过' }}</p>
        <p v-if="attempt.total_count">通过 {{ attempt.passed_count }}/{{ attempt.total_count }} · 文字建议 {{ attempt.provided_advice ?? 0 }} · 采纳 {{ attempt.applied_proposals ?? 0 }}/{{ attempt.provided_proposals ?? 0 }}份提案</p>
        <details v-if="attempt.run_id"><summary>查看回执 · {{ attempt.counts_for_growth === false ? '仅保留历史' : attempt.counts_for_growth === true ? '计入本次成长统计' : '核对原记录' }}</summary>
          <p>{{ attempt.feedback }}</p><small>运行 {{ attempt.run_id }} · 版本 {{ attempt.task_version || '未记录' }} · 范围 {{ attempt.case_scope_id || '未记录' }}</small>
        </details>
        <button v-if="original.some(t => t.turn_id === attempt.turn_id)" class="lz-link" @click="emit('jump', attempt.turn_id)">查看对应回答</button>
      </article>
      <button v-if="ledger.length > visibleRuns" class="lz-link" @click="visibleRuns += 10">查看更多练习记录</button>
    </details>
    <details @toggle="loadCards">
      <summary>看另一种实现 · 源码对照</summary>
      <p v-if="loading">正在读取教学代码…</p>
      <p role="alert" v-if="failure">{{ failure }}</p>
      <template v-if="current">
        <label>对照方向
          <select v-model="selected"><option v-for="card in references" :value="card.id" :key="card.id">{{ card.title }}</option></select>
        </label>
        <p>{{ current.design_question }}</p>
        <div class="compare">
          <div v-if="cited.length">
            <strong>本场引用过的实现 · {{ cited.length }}处</strong>
            <details v-for="s in cited.slice(0, 6)" :key="s.version + s.path + s.line">
              <summary>{{ [s.path, lineLabel(s.line)].filter(Boolean).join(' · ') }} · {{ s.version.slice(0,10) }}</summary><pre>{{ s.excerpt }}</pre>
            </details>
          </div>
          <div>
            <strong>教学实现</strong>
            <pre>{{ current.excerpt }}</pre>
            <details class="source-meta"><summary>查看代码出处</summary>
              <p>{{ [current.path, lineLabel(current.line_start, current.line_end)].filter(Boolean).join(' · ') }}</p>
              <small>{{ current.license }} · SHA-256 {{ current.commit }}</small>
            </details>
            <p v-for="item in current.tradeoffs">{{ item }}</p>
            <a v-if="current.reference_url" :href="current.reference_url" target="_blank" rel="noopener noreferrer">对照阅读 · {{ current.project.split(' · ').at(-1) }}</a>
          </div>
        </div>
        <DeliveryComparison v-if="current.id === 'ref-transactional-outbox'" />
      </template>
    </details>
    <details>
      <summary>核对简历表述</summary>
      <p v-if="!drafts.length">补充你的分工后，这里会给出改写建议。</p>
      <article v-for="item in drafts" :key="item.position">
        <strong>{{ item.name }}</strong><p>分工原话 · {{ item.duty }}</p>
        <p v-if="item.conservative">保守写法 · {{ item.conservative }}</p>
        <p v-else>写一句你实际完成的工作。</p>
        <small v-if="item.gaps.length">{{ item.gaps.join('。') }}</small>
        <div v-if="copies[item.position] === undefined" class="lz-row">
          <button v-if="item.conservative" class="lz-link" @click="copyLine(item.conservative)">复制保守写法</button>
          <button class="lz-link" @click="copies[item.position]=item.conservative">另拟一版</button>
        </div>
        <template v-else>
          <label>临时草稿 · 不修改原档案<textarea v-model="copies[item.position]" rows="3" /></label>
          <button class="lz-secondary" @click="copyLine(copies[item.position])">复制草稿</button>
          <button class="lz-link" @click="delete copies[item.position]">放弃草稿</button>
        </template>
      </article>
      <p v-if="copyMessage" role="status">{{ copyMessage }}</p>
    </details>
  </section>
</template>
<style scoped>
.evidence-study { margin: 14px 0; overflow-wrap:anywhere; min-width:0; }
.trace { margin-top:9px; }
.trail { display:grid; gap:12px; margin:12px 0 0 6px; padding-left:15px; border-left:2px solid var(--line); }
.trail section { position:relative; min-width:0; }
.trail section::before { content:""; position:absolute; width:8px; height:8px; top:.55em; left:-20px; background:var(--lz-accent); border-radius:50%; }
.trail pre { white-space:pre-wrap; overflow:auto; padding:10px; background:var(--veil); }
.evidence-study h2 { font-size: 1.15rem; margin: 0 0 8px; }
.evidence-study > details { border-top: 1px solid var(--line); padding: 9px 0; }
.evidence-study article { padding: 10px 0; border-bottom: 1px solid var(--line); }
.evidence-study p { margin: 5px 0; }
.evidence-study select, textarea { width:100%; max-width:100%; }
.compare { display:grid; grid-template-columns: repeat(auto-fit,minmax(min(100%,340px),1fr)); gap:18px; }
.compare > div { min-width:0; }
.compare pre { white-space:pre-wrap; max-height:320px; overflow:auto; }
small { color:var(--sub); }
</style>
