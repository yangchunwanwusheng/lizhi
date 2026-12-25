<script setup lang="ts">
import { ref, onMounted, watch } from 'vue'
import {
  Download, ChartNoAxesColumn, History, FileCode2, NotebookPen, ClipboardCheck,
  Copy,
  Check,
  RefreshCw,
  FileJson,
  ArrowRight,
  Loader2,
} from 'lucide-vue-next'
import { api, type StudioReport } from '../api'
import DeliveryReview from './DeliveryReview.vue'
import { trackStatusLabel } from '../i18n'

const props = defineProps<{
  missionId: string
}>()

const emit = defineEmits<{
  (e: 'navigate', tab: string): void
  (e: 'open-lab', id: string): void
}>()

const report = ref<StudioReport | null>(null)
const forecastStatus = {
  pending: '预测已封存，等待首次复测',
  observed: '已对照首次复测',
  expired: '已开始下一场面试，本次不核对',
  exposed: '有提示或其他任务的接触记录，未计入',
  changed: '复测条件有变化，未计入',
  incomplete: '首次执行未完成，未计入',
  unlinked: '无法确认预测早于提交，未计入',
  intervened: '期间已做过同技能的其他练习，未计入',
  invalid: '预测记录无法验证，未计入',
}
function revealEvidence(turnId: string) {
  const row = document.getElementById('event-' + turnId)
  const session = row?.closest('details')
  if (!row || !session) return
  session.open = true
  row.focus({ preventScroll: true })
  row.scrollIntoView({ block: 'center' })
}

const playbackLabel = {
  reply: '复述结束后听到回应，已让话，等待本人确认',
  intent: '本地声学模型连续检测到接话，已请求停播',
  ended: '朗读结束', cancelled: '手动或切换时停止', command: '听到暂停指令',
  words: '听到接话内容，已请求停播', syllable: '听到音节变化，已请求停播',
  articulation: '听到连续发音，已请求停播', sustained: '听到持续讲话，已请求停播', error: '朗读出错',
}
const loading = ref(false)
const errorMsg = ref('')
const copiedIdx = ref<number | null>(null)
let requestId = 0

async function loadReport() {
  const currentRequest = ++requestId
  const missionId = props.missionId
  report.value = null
  errorMsg.value = ''
  loading.value = Boolean(missionId)
  if (!missionId) return
  try {
    const result = await api.getStudioReport(missionId)
    if (currentRequest === requestId) report.value = result
  } catch (err: any) {
    if (currentRequest === requestId) errorMsg.value = err?.message || '无法生成能力与改写报告'
  } finally {
    if (currentRequest === requestId) loading.value = false
  }
}

onMounted(loadReport)
watch(() => props.missionId, loadReport)

function downloadFile(filename: string, content: string, mime: string) {
  const blob = new Blob([content], { type: mime })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
}

function exportMarkdown() {
  if (!report.value) return
  downloadFile(`proofpilot-report-${props.missionId.slice(0, 8)}.md`, report.value.markdown, 'text/markdown;charset=utf-8')
}

function exportJson() {
  if (!report.value) return
  downloadFile(
    `proofpilot-evidence-${props.missionId.slice(0, 8)}.json`,
    JSON.stringify(report.value, null, 2),
    'application/json;charset=utf-8',
  )
}

async function copySuggestion(text: string, idx: number) {
  try {
    await navigator.clipboard.writeText(text)
    copiedIdx.value = idx
    setTimeout(() => {
      if (copiedIdx.value === idx) copiedIdx.value = null
    }, 1800)
  } catch {
    // ignore clipboard error
  }
}
</script>

<template>
  <div class="report-page">
    <article>
      <header class="report-title">
        <div>
          <h1>面试诊断报告</h1>
          <p>回看每次追问、实战结果和判断依据。</p>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <button
            @click="loadReport"
            :disabled="loading"
            class="inline-flex items-center gap-1.5 rounded-md btn-secondary px-2.5 py-1.5 text-xs cursor-pointer"
          >
            <Loader2 v-if="loading" class="h-3.5 w-3.5 animate-spin" />
            <RefreshCw v-else class="h-3.5 w-3.5" />
            <span>刷新</span>
          </button>
          <button
            @click="exportJson"
            :disabled="!report"
            class="inline-flex items-center gap-1.5 rounded-md btn-secondary px-3 py-1.5 text-xs disabled:opacity-50 cursor-pointer"
          >
            <FileJson class="h-3.5 w-3.5 text-brand" />
            <span>导出 JSON</span>
          </button>
          <button
            @click="exportMarkdown"
            :disabled="!report"
            class="inline-flex items-center gap-1.5 rounded-md btn-primary px-3.5 py-1.5 text-xs font-medium disabled:opacity-50 cursor-pointer"
          >
            <Download class="h-3.5 w-3.5" />
            <span>导出 Markdown 报告</span>
          </button>
        </div>
      </header>

      <div v-if="errorMsg" class="border-l-2 border-warning bg-warning/[0.08] px-4 py-3 text-xs text-warning">
        {{ errorMsg }}
      </div>

      <template v-if="report">
        <section class="sheet metrics">
          <div>
            <div class="text-sm text-muted">已独立认证技能</div>
            <div class="mt-1 text-[22px] font-semibold font-mono tabular-nums text-success">
              {{ report.summary.certified_skills.length }}<span class="text-xs font-normal text-muted"> / 8</span>
            </div>
          </div>
          <div>
            <div class="text-sm text-muted">源码问答轮次</div>
            <div class="mt-1 text-[22px] font-semibold font-mono tabular-nums text-ink">
              {{ report.summary.counterfactual_rounds }}
            </div>
          </div>
          <div>
            <div class="text-sm text-muted">拦截的错误扣分项</div>
            <div class="mt-1 text-[22px] font-semibold font-mono tabular-nums text-brand">
              {{ report.summary.false_gaps_intercepted }}
            </div>
          </div>
          <div>
            <div class="text-sm text-muted">实战通过次数</div>
            <div class="mt-1 text-[22px] font-semibold font-mono tabular-nums text-ink">
              {{ report.summary.sandbox_passed }}<span class="text-xs font-normal text-muted"> / {{ report.summary.sandbox_attempts }}</span>
            </div>
          </div>
        </section>


        <section v-if="report.transfer_forecasts?.length" class="sheet forecasts space-y-3">
          <h2><ClipboardCheck/>面试后的首次复测</h2>
          <p class="text-xs leading-relaxed text-subtle">用一道新题核对面试官的判断。只记录首次运行，重做不会改写结果。实验预测不计入能力认证。</p>
          <article v-for="item in report.transfer_forecasts" :key="item.digest"
                   class="forecast-item text-sm space-y-2">
            <div class="flex flex-wrap items-center justify-between gap-3">
              <strong>{{ item.title }}</strong>
              <button v-if="item.status === 'pending'" class="btn-primary rounded px-3 py-1 text-xs"
                      @click="emit('open-lab', item.lab_id)">打开本次复测</button>
            </div>
            <p class="text-brand">{{ forecastStatus[item.status] }}<span v-if="item.status === 'observed'"> · 首次{{ item.passed ? '通过' : '未通过' }}</span></p>
            <details class="text-xs text-subtle">
              <summary class="cursor-pointer">查看封存依据 · {{ item.n }}条经原样运行核对的预测</summary>
              <div v-if="item.status === 'observed' && item.probability != null" class="space-y-2 my-3">
                <p>实验基线在面试结束时预测首次通过概率为 <strong>{{ (item.probability * 100).toFixed(1) }}%</strong>，本次平方误差为 {{ item.brier }}。</p>
                <p>预测尚未校准。{{ item.n === 1 ? '仅凭一次运行预测，无法判断你能否独立完成其他任务。' : '它仅用于检查面试官的判断，不代表你的能力分。' }}</p>
                <button v-for="(fact,i) in item.evidence" :key="fact.turn_id" class="fact-link" @click="revealEvidence(fact.turn_id)">
                  第{{ i + 1 }}条 · 原题预测{{ fact.matched ? '与运行结果一致' : '与运行结果不符' }} <span>查看原话与回执</span><ArrowRight :size="14"/>
                </button>
              </div>
              <p class="mt-1 break-all">场次 {{ item.session_id.slice(0, 8) }} · {{ item.policy }} · 摘要 {{ item.digest }}</p>
            </details>
          </article>
        </section>
        <section v-if="report.interview_timelines?.length" class="sheet history space-y-3">
          <h2><History/>面试过程记录</h2>
          <details v-for="session in report.interview_timelines" :key="session.session_id" class="text-sm">
            <summary class="cursor-pointer">{{ session.started_at ? new Date(session.started_at).toLocaleString('zh-CN') : session.session_id.slice(0, 8) }} · {{ session.events.length }}条记录{{ session.finished_at ? ' · 已结束' : '' }}</summary>
            <DeliveryReview :items="session.events" :session-id="session.session_id" :can-rehearse="!!session.finished_at"/>
            <div v-if="session.plan" class="my-3 space-y-2">
              <p>{{ session.plan.profile.role }} · {{ session.plan.material.repository || '岗位面试' }}</p>
              <div class="flex flex-wrap gap-2">
                <button v-for="(part, i) in session.plan.stages" :key="part.id" class="btn-secondary text-xs"
                  :disabled="!session.events.some(e => e.stage_id===part.id)"
                  @click="revealEvidence(session.events.find(e=>e.stage_id===part.id)!.event_id)">
                  {{part.title}} · {{session.stage_history?.[i]?.status==='skipped'?'已跳过':
                    session.stage_history?.[i] ? session.stage_history[i].turns+'轮' :
                    session.events.some(e=>e.stage_id===part.id)?'进行中':'未进行'}}
                </button>
              </div>
            </div>
            <ol class="event-list">
              <li v-for="event in session.events" :key="event.event_id" :id="'event-' + event.event_id" tabindex="-1">
                <time :datetime="event.recorded_at">{{ new Date(event.recorded_at).toLocaleTimeString('zh-CN', { hour12: false }) }}</time>
                <strong>{{event.stage_title ? event.stage_title+' · ' : ''}}{{ event.title }}</strong>
                <span v-if="event.mode"> · {{event.mode==='vibe'?'Vibe Coding':'代码实战'}}</span>
                <span v-if="event.origin">{{ event.origin === 'interviewer' ? ' · 接受面试官邀请' : ' · 自主进入' }}</span>
                <p v-if="event.stage === 'practice_opened' && event.goal">{{ event.goal }}</p>
                <details v-if="event.source_sha256" class="text-xs text-subtle">
                  <summary class="cursor-pointer">查看本次提交摘录 · {{ event.source_sha256.slice(0, 12) }} · 试跑{{ event.trial_count }}次</summary>
                  <pre class="overflow-x-auto">{{ event.source_excerpt }}</pre>
                  <p>回执 {{ event.receipt_id }} · {{ event.execution }}</p>
                </details>
                <p v-if="event.stage === 'practice_returned'">{{event.lab_title}} · {{event.result_summary}}{{event.assistance?.length?' · AI协作'+event.assistance.length+'次':event.hinted?' · 使用过提示':''}}
                  <span v-if="event.practice_seconds!=null"> · 实战用时{{event.practice_seconds}}秒</span>
                </p>
                <p v-else-if="event.stage === 'control'">面试官　{{ event.next_question }}</p>
                <p v-else>{{ event.question || event.lab_title || event.lab_id }}</p>
                <p v-if="event.answer" class="mt-1 text-brand">{{event.stage==='coding_help'?'助手建议':'你的回答'}}　{{ event.answer }}</p>
                <p v-if="event.board" class="whitespace-pre-wrap">设计白板　{{event.board}}</p>
                <p v-if="event.oral_only">已选择口头推演。</p>
                <button v-if="event.correction_of" class="text-brand underline" @click="revealEvidence(event.correction_of)">查看更正前的原话</button>
                <p v-if="event.summary && !event.retracted && session.finished_at">{{event.summary}}</p>
                <button v-if="event.decision?.reference" class="text-brand underline" @click="revealEvidence(event.decision.reference)">
                  {{event.decision.link==='addressed'?'回应了前序疑点':'接着前序问题追问'}} · 回看原话
                </button>
                <p v-if="event.gaps?.length && !event.retracted && session.finished_at" class="text-amberink">
                  {{session.events.some(later=>later.decision?.link==='addressed' && later.decision.reference===event.event_id)?'当时的疑点，后续已回应':'待核实'}} · {{event.gaps.join('；')}}
                </p>
                <p v-if="event.evidence_decision?.action === 'retry_probe'" class="text-subtle">
                  选取{{ event.evidence_decision.steps }}次投递 · {{ event.evidence_decision.reason }}
                </p>
                <p v-if="event.focus_test" class="rounded-lg bg-well p-3">
                  本轮重点 · {{ event.focus_test.name }} · {{ event.focus_test.passed ? '通过' : '未通过' }}
                </p>
                <p v-if="event.rule_offer" class="mt-1 text-subtle">面试官当时的复述　<code>{{ event.rule_offer.expression }}</code></p>
                <p v-if="event.rule_offer?.selection" class="text-subtle text-xs">
                  选题时有{{ event.rule_offer.selection.eligible_inputs }}个可区分输入。按有限的候选行为推演，最坏情况下剩{{ event.rule_offer.selection.max_remaining }}/{{ event.rule_offer.selection.behaviors }}组。
                </p>
                <div v-if="event.case_decision" class="my-2 rounded-lg border border-line bg-well p-3">
                  <strong>边界预测</strong>　<code>{{ event.case_decision.call }} → {{ event.case_decision.predicted }}</code>
                  <p>{{ event.case_decision.reason }}</p>
                </div>
                <p v-if="event.rule_response" class="text-brand">{{ {confirm: '本人确认了复述', correct: '本人已更正复述', unconfirmed: '复述未获确认'}[event.rule_response] }}</p>
                <p v-if="event.static_review" class="text-subtle">{{ event.static_summary }}
                  <span v-if="event.static_review.model_verdict !== event.verdict">面试官初步意见已在反馈前更正。</span>
                </p>
                <p v-if="event.retracted" class="text-amberink">当时{{ event.verdict === 'contradicted' ? '否定' : '认可' }}了这项预测，回场后已撤回，不计入能力观察。</p>
                <p v-if="event.retracted && event.withdrawn_summary" class="text-xs text-subtle">已撤回的理由　{{ event.withdrawn_summary }}</p>
                <p v-if="event.previous_change === 'retract'">原题 · 面试官已撤回原判</p>
                <p v-else-if="event.previous_change === 'unresolved'">原题 · 本次实战尚不能裁决原判</p>
                <p v-else-if="event.previous_change === 'confirm'">原题 · 本次实战支持原判</p>
                <p v-if="event.reason" class="text-subtle">{{ event.reason }}</p>
                <p v-if="event.new_input_check" class="mt-2 border-l-2 border-brand pl-2 text-brand">
                  {{ event.new_input_check.source_turn ? '口答新输入' : '回场新输入' }} <code>{{ event.new_input_check.call }}</code> · 预测 <code>{{ event.new_input_check.predicted }}</code>
                  <span v-if="event.new_input_check.matched != null"> · 实测 <code>{{ event.new_input_check.actual }}</code> · {{ event.new_input_check.matched ? '一致' : '与预测不同' }}</span>
                  <span v-else> · 运行未完成，未判定</span>
                </p>
                <p v-for="(play, i) in event.voice_playbacks" :key="i" class="text-subtle">
                  朗读记录{{ i + 1 }} · {{ playbackLabel[play.outcome] }}（开始后{{ play.end_ms }}毫秒）
                  <span v-if="play.first_ack_ms != null"> · 首次识别到附和在{{ play.first_ack_ms }}毫秒</span>
                  <span v-if="play.first_playback_match_ms != null"> · {{ play.first_playback_match_ms }}毫秒时听写与已播题干重合</span>
                  <span v-if="play.reference_blocks != null"> · 同步参考{{ play.reference_blocks }}块，尝试抑制{{ play.reduced_blocks }}块</span>
                  <span v-if="play.intent_frames != null"> · 快速让话已处理{{ play.intent_frames }}个40毫秒片段</span>
                </p>
              </li>
            </ol>
          </details>
        </section>
        <section v-if="report.source_review" class="sheet sources space-y-4">
          <h2><FileCode2/>项目主张与源码核对</h2>
          <p class="text-xs text-subtle">
            {{ report.source_review.origin === 'none' ? '本次只提交了简历，尚未关联源码。' : '请逐条对照主张与摘录，确认源码是否支持所述行为。' }}
            <span v-if="report.source_review.origin === 'example'">本次使用内置示例。</span>
            <span v-else-if="report.source_review.origin === 'legacy'">历史摘录的原文件行号待复核。</span>
            <span v-else-if="report.source_review.origin === 'file'" class="block break-all font-mono">所选文件 {{ report.source_review.filename }} · SHA-256 {{ report.source_review.source_file_sha256 }}</span>
            <span v-if="report.source_review.origin === 'repository'" class="font-mono">版本 {{ report.source_review.commit }}</span>
          </p>
          <article v-for="(row, idx) in report.source_review.claims" :key="idx" class="space-y-2">
            <h3 class="text-sm font-medium">{{ row.claim }}</h3>
            <p v-if="row.example_check" class="text-sm text-body">扫描时的静态预检 · {{ row.example_check.status === 'unknown' ? '静态分析未能确定结果。若已运行，请查看本场实战记录。' : row.example_check.summary }}
              <span v-if="row.example_check.path" class="font-mono text-xs">{{ row.example_check.path }} · L{{ row.example_check.line }}</span>
            </p>
            <p v-if="row.held_back" class="text-xs text-subtle">有{{ row.held_back }}段摘录你停用或撤回了，不再列出。</p>
            <p v-else-if="!row.evidence.length" class="text-xs text-subtle">本次扫描没有可核对的源码摘录。</p>
            <details v-for="(span, n) in row.evidence" :key="n" :open="idx === 0 && n === 0" class="rounded border border-line p-3 text-xs">
              <summary class="cursor-pointer break-all font-mono">{{ span.path }}<span v-if="span.line_start"> · L{{ span.line_start }}–L{{ span.line_end }}</span></summary>
              <pre class="my-2 max-h-72 overflow-auto whitespace-pre text-body"><code>{{ span.excerpt }}</code></pre>
              <a v-if="span.url" :href="span.url" target="_blank" rel="noopener noreferrer" class="text-brand underline">查看固定版本源码</a>
            </details>
          </article>
          <details v-if="report.source_review.practice_choices?.length" class="space-y-2">
            <summary class="cursor-pointer text-sm text-brand">选择下一项练习</summary>
            <button v-for="lab in report.source_review.practice_choices" :key="lab.id" type="button"
              class="block rounded btn-secondary px-3 py-1.5 text-left text-xs" @click="emit('open-lab', lab.id)">
              {{ lab.title }}
            </button>
          </details>
        </section>

        <section class="sheet space-y-4">
          <div class="flex items-center justify-between">
            <h2><NotebookPen/>简历表述与改写建议</h2>
            <button
              v-if="!report.source_review || report.source_review.origin === 'none'"
              @click="emit('navigate', 'quickscan')"
              class="inline-flex items-center gap-1 text-xs text-brand hover:underline cursor-pointer"
            >
              <span>{{ report.source_review ? '补充仓库并核对源码' : '提交主张并核对源码' }}</span>
              <ArrowRight class="h-3.5 w-3.5" />
            </button>
          </div>

          <div v-if="!report.resume_rewrites.length" class="text-xs text-muted py-2">
            {{ report.source_review ? '本次没有自动改写建议。' : '完成源码体检后可查看改写建议。' }}
          </div>

          <div v-else class="space-y-5">
            <div
              v-for="(item, idx) in report.resume_rewrites"
              :key="idx"
              class="space-y-2.5 pb-5 border-b border-line last:border-b-0"
            >
              <div class="space-y-1">
                <div class="flex items-center gap-2 text-sm text-warning">
                  <span class="h-1.5 w-1.5 rounded-full bg-warning" />
                  <span>原高风险表述 {{ idx + 1 }}</span>
                </div>
                <p class="text-sm text-body leading-relaxed pl-3.5">{{ item.original }}</p>
                <p class="text-xs text-amberink pl-3.5">诊断说明：{{ item.issue }}</p>
              </div>

              <div class="border-l-2 border-success bg-paper px-3.5 py-2.5 space-y-1.5">
                <div class="flex items-center justify-between">
                  <span class="text-xs font-medium text-success">推荐防追问改写</span>
                  <button
                    @click="copySuggestion(item.suggestion, idx)"
                    class="inline-flex items-center gap-1 rounded px-2 py-0.5 text-xs text-subtle hover:bg-soft hover:text-ink cursor-pointer"
                  >
                    <Check v-if="copiedIdx === idx" class="h-3 w-3 text-success" />
                    <Copy v-else class="h-3 w-3" />
                    <span>{{ copiedIdx === idx ? '已复制' : '复制改写' }}</span>
                  </button>
                </div>
                <p class="text-sm text-ink leading-relaxed">{{ item.suggestion }}</p>
              </div>
            </div>
          </div>
        </section>

        <section class="sheet space-y-3">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h2><ChartNoAxesColumn/>工程能力记录</h2>
            <span class="text-xs text-muted">独立记录只计每道复测题首次提交且无提示、完成判分的结果</span>
          </div>

          <div class="overflow-x-auto border-y border-line">
            <table class="w-full min-w-[680px] text-left text-sm">
              <thead>
                <tr class="border-b border-line text-xs text-muted whitespace-nowrap">
                  <th class="py-2.5 pr-4 font-medium">工程能力域</th>
                  <th class="py-2.5 px-3 font-medium">成长轨</th>
                  <th class="py-2.5 px-3 font-medium">认证估计（90%区间）</th>
                  <th class="py-2.5 px-3 font-medium">序贯检验值</th>
                  <th class="py-2.5 px-3 font-medium">独立复测通过</th>
                  <th class="py-2.5 pl-3 font-medium">状态</th>
                </tr>
              </thead>
              <tbody class="divide-y divide-line">
                <tr v-for="(track, sid) in report.bora.skill_tracks" :key="sid" class="hover:bg-soft whitespace-nowrap">
                  <td class="py-2.5 pr-4 font-medium text-ink">{{ track.label }}</td>
                  <td v-if="track.status === 'unobserved'" class="py-2.5 px-3 text-muted">暂无观察</td>
                  <td v-else class="py-2.5 px-3 font-mono tabular-nums text-brand">{{ Math.round(track.coaching_score * 100) }}%</td>
                  <td v-if="!track.clean_correct && !track.clean_incorrect" class="py-2.5 px-3 text-muted">暂无独立复测</td>
                  <td v-else class="py-2.5 px-3 font-mono tabular-nums text-body">
                    {{ Math.round(track.cert_mean * 100) }}%
                    <span class="text-muted">
                      [{{ Math.round(track.cert_ci[0] * 100) }}%, {{ Math.round(track.cert_ci[1] * 100) }}%]
                    </span>
                  </td>
                  <td class="py-2.5 px-3 font-mono tabular-nums text-subtle">
                    {{ track.sprt_llr > 0 ? '+' : '' }}{{ track.sprt_llr }}
                  </td>
                  <td class="py-2.5 px-3 font-mono tabular-nums text-subtle">
                    {{ track.clean_correct }}/{{ track.clean_correct + track.clean_incorrect }}
                    <span v-if="track.contaminated_count > 0" class="font-sans text-xs text-amberink ml-1">
                      拦截 {{ track.contaminated_count }}
                    </span>
                  </td>
                  <td class="py-2.5 pl-3">
                    <span class="inline-flex items-center gap-1.5 text-sm" :style="{ color: trackStatusLabel(track.status).text }">
                      <span class="h-1.5 w-1.5 rounded-full" :style="{ backgroundColor: trackStatusLabel(track.status).dot }" />
                      {{ trackStatusLabel(track.status).label }}
                    </span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
      </template>
    </article>
  </div>
</template>

<style scoped>
.report-page{padding:30px clamp(16px,3vw,48px) 60px;overflow-wrap:anywhere}
.report-page>article{max-width:1080px;margin:auto;display:grid;gap:18px;grid-template-columns:minmax(0,1fr)}
.report-title{display:flex;align-items:center;justify-content:space-between;gap:18px;flex-wrap:wrap;margin-bottom:5px}
.report-title h1{font-weight:650;font-size:25px;letter-spacing:.02em}
.report-title p{margin-top:6px;color:var(--color-subtle);font-size:14px}
.sheet{padding:22px 25px;min-width:0}
.sheet h2{display:flex;align-items:center;gap:10px;color:var(--color-ink);font-size:17px;font-weight:650}
.sheet h2 svg{width:19px;height:19px;color:var(--color-brand)}
.metrics{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));padding:22px 0}
.metrics>div{padding:0 25px}
.metrics>div+div{border-left:1px solid var(--color-line)}
.metrics .font-mono{font-family:var(--display);font-size:27px;line-height:1.35;color:var(--color-ink)}
.forecast-item{border-radius:10px;border:1px solid #d3e8df;background:#f4f9f7;padding:16px 18px}
.fact-link{display:flex;align-items:center;gap:6px;flex-wrap:wrap;text-align:left;color:var(--color-brand)}
.fact-link span{font-weight:600;text-decoration:underline;text-underline-offset:3px}
.history>details{border-top:1px solid var(--color-line);padding-top:13px}
.history summary{color:var(--color-brand);font-weight:500}
.event-list{padding:19px 2px 0 9px}
.event-list li{position:relative;padding:0 0 20px 24px;line-height:1.85}
.event-list li:last-child{padding-bottom:0}
.event-list li:not(:last-child):after{content:'';position:absolute;top:14px;bottom:-8px;left:0;width:1px;background:var(--color-edge)}
.event-list li:before{content:'';position:absolute;left:-4px;top:8px;width:9px;height:9px;border-radius:50%;background:var(--color-brand);box-shadow:0 0 0 4px var(--color-mint)}
.event-list li:focus{outline:2px solid #a3cfc3;outline-offset:5px;border-radius:8px;background:var(--color-well)}
.event-list li p{margin-top:4px}
.event-list time{float:right;font:12px/2 var(--font-mono);color:var(--color-muted)}
.event-list pre,.sources details[open]{background:var(--color-well);padding:12px;border-radius:8px}
.sources article{padding-top:16px;border-top:1px solid var(--color-line)}
.sources h3{font-size:15px;font-weight:600}
@media(max-width:680px){
 .report-page{padding:18px 12px}.report-title h1{font-size:22px}.report-title button{font-size:12px;padding:8px 9px}
 .sheet{padding:16px 15px}.metrics{grid-template-columns:1fr 1fr;gap:16px 0;padding:16px 0}
 .metrics>div{padding:0 15px}.metrics>div:nth-child(3){border:0}.metrics .font-mono{font-size:24px}
 .forecast-item{padding:12px}.event-list li{padding-left:16px}.event-list time{float:none;display:block}
}
</style>
