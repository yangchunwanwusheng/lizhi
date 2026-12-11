<script setup lang="ts">
import { ref, onMounted, watch } from 'vue'
import {
  Download,
  Copy,
  Check,
  RefreshCw,
  FileJson,
  ArrowRight,
  Loader2,
} from 'lucide-vue-next'
import { api, type StudioReport } from '../api'
import { trackStatusLabel } from '../i18n'

const props = defineProps<{
  missionId: string
}>()

const emit = defineEmits<{
  (e: 'navigate', tab: string): void
  (e: 'open-lab', id: string): void
}>()

const report = ref<StudioReport | null>(null)
const playbackLabel = {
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
  <!-- Obsidian Editorial Document Reading Layout -->
  <div class="px-5 py-7 lg:px-8">
    <article class="max-w-[880px] mx-auto space-y-8">
      <!-- Document Title & Export Toolbar -->
      <header class="flex flex-wrap items-end justify-between gap-4 pb-5 border-b border-white/[0.075]">
        <div class="space-y-1">
          <h1 class="text-[20px] font-semibold tracking-tight text-[#EAEAEF]">工程能力诊断与简历改写报告</h1>
          <p class="text-[12.5px] text-[#70707C]">
            基于真实源码 AST 取证、多轮反事实追问、隔离沙盒实操与 BORA 3.0 双轨账本自动汇总
          </p>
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
            <FileJson class="h-3.5 w-3.5 text-[#8B7CF6]" />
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

      <div v-if="errorMsg" class="border-l-2 border-[#E56B6F] bg-[#E56B6F]/[0.08] px-4 py-3 text-xs text-[#F29CA0]">
        {{ errorMsg }}
      </div>

      <template v-if="report">
        <section v-if="report.interview_timelines?.length" class="space-y-3">
          <h2 class="text-base font-medium">面试过程记录</h2>
          <details v-for="session in report.interview_timelines" :key="session.session_id" class="text-sm">
            <summary class="cursor-pointer">{{ session.started_at ? new Date(session.started_at).toLocaleString('zh-CN') : session.session_id.slice(0, 8) }} · {{ session.events.length }}条记录{{ session.finished_at ? ' · 已结束' : '' }}</summary>
            <ol class="mt-2 space-y-2 border-l border-white/15 pl-4">
              <li v-for="event in session.events" :key="event.event_id">
                <strong>{{ event.title }}</strong>
                <p v-if="event.stage === 'practice_returned'">{{ event.lab_title }} · {{ event.result_summary }}{{ event.hinted ? ' · 使用过提示' : '' }}</p>
                <p v-else>{{ event.question || event.lab_title || event.lab_id }}</p>
                <p v-if="event.answer" class="mt-1 text-[#C4B5FD]">你的回答　{{ event.answer }}</p>
                <p v-if="event.previous_change === 'retract'">面试官已撤回原判</p>
                <p v-else-if="event.previous_change === 'unresolved'">本次实战尚不能裁决原判</p>
                <p v-else-if="event.previous_change === 'confirm'">本次实战支持原判</p>
                <p v-if="event.reason" class="text-[#A4A4AF]">{{ event.reason }}</p>
                <p v-for="(play, i) in event.voice_playbacks" :key="i" class="text-[#A4A4AF]">
                  朗读记录{{ i + 1 }} · {{ playbackLabel[play.outcome] }}（开始后{{ play.end_ms }}毫秒）
                  <span v-if="play.first_ack_ms != null"> · 首次识别到附和在{{ play.first_ack_ms }}毫秒</span>
                </p>
              </li>
            </ol>
          </details>
        </section>
        <!-- Compact Inline Metric Strip (No Bloated KPI Boxes) -->
        <section class="grid grid-cols-2 sm:grid-cols-4 gap-4 pb-6 border-b border-white/[0.07]">
          <div>
            <div class="text-[11.5px] text-[#70707C]">已独立认证技能</div>
            <div class="mt-1 text-[22px] font-semibold font-mono tabular-nums text-[#7DD4AE]">
              {{ report.summary.certified_skills.length }}<span class="text-xs font-normal text-[#62626D]"> / 8</span>
            </div>
          </div>
          <div>
            <div class="text-[11.5px] text-[#70707C]">反事实追问轮次</div>
            <div class="mt-1 text-[22px] font-semibold font-mono tabular-nums text-[#EAEAEF]">
              {{ report.summary.counterfactual_rounds }}
            </div>
          </div>
          <div>
            <div class="text-[11.5px] text-[#70707C]">对抗复核拦截伪缺口</div>
            <div class="mt-1 text-[22px] font-semibold font-mono tabular-nums text-[#C4B5FD]">
              {{ report.summary.false_gaps_intercepted }}
            </div>
          </div>
          <div>
            <div class="text-[11.5px] text-[#70707C]">隔离沙盒通过</div>
            <div class="mt-1 text-[22px] font-semibold font-mono tabular-nums text-[#EAEAEF]">
              {{ report.summary.sandbox_passed }}<span class="text-xs font-normal text-[#62626D]"> / {{ report.summary.sandbox_attempts }}</span>
            </div>
          </div>
        </section>

        <section v-if="report.source_review" class="space-y-4">
          <h2 class="text-[14.5px] font-semibold">项目主张与源码核对</h2>
          <p class="text-xs text-[#A4A4AF]">
            {{ report.source_review.origin === 'none' ? '本次只提交了简历，尚未关联源码。' : '请逐条对照主张与摘录，确认源码是否支持所述行为。' }}
            <span v-if="report.source_review.origin === 'example'">本次使用内置示例。</span>
            <span v-else-if="report.source_review.origin === 'legacy'">历史摘录的原文件行号待复核。</span>
            <span v-else-if="report.source_review.origin === 'file'" class="block break-all font-mono">所选文件 {{ report.source_review.filename }} · SHA-256 {{ report.source_review.source_file_sha256 }}</span>
            <span v-if="report.source_review.origin === 'repository'" class="font-mono">版本 {{ report.source_review.commit }}</span>
          </p>
          <article v-for="(row, idx) in report.source_review.claims" :key="idx" class="space-y-2">
            <h3 class="text-[13px] font-medium">{{ row.claim }}</h3>
            <p v-if="row.example_check" class="text-sm text-[#D4D4DC]">{{ row.example_check.summary }}
              <span v-if="row.example_check.path" class="font-mono text-xs">{{ row.example_check.path }} · L{{ row.example_check.line }}</span>
            </p>
            <p v-if="!row.evidence.length" class="text-xs text-[#A4A4AF]">本次扫描没有可核对的源码摘录。</p>
            <details v-for="(span, n) in row.evidence" :key="n" :open="n === 0" class="rounded border border-white/10 p-3 text-xs">
              <summary class="cursor-pointer break-all font-mono">{{ span.path }}<span v-if="span.line_start"> · L{{ span.line_start }}–L{{ span.line_end }}</span></summary>
              <pre class="my-2 max-h-72 overflow-auto whitespace-pre text-[#D4D4DC]"><code>{{ span.excerpt }}</code></pre>
              <a v-if="span.url" :href="span.url" target="_blank" rel="noopener noreferrer" class="text-[#C4B5FD] underline">查看固定版本源码</a>
            </details>
          </article>
          <details v-if="report.source_review.practice_choices?.length" class="space-y-2">
            <summary class="cursor-pointer text-sm text-[#C4B5FD]">选择下一项练习</summary>
            <button v-for="lab in report.source_review.practice_choices" :key="lab.id" type="button"
              class="block rounded btn-secondary px-3 py-1.5 text-left text-xs" @click="emit('open-lab', lab.id)">
              {{ lab.title }}
            </button>
          </details>
        </section>

        <!-- Section 1: Obsidian Callout Resume Rewrites -->
        <section class="space-y-4">
          <div class="flex items-center justify-between">
            <h2 class="text-[14.5px] font-semibold text-[#EAEAEF]">一、高风险简历表述与防追问改写建议</h2>
            <button
              v-if="!report.source_review || report.source_review.origin === 'none'"
              @click="emit('navigate', 'quickscan')"
              class="inline-flex items-center gap-1 text-xs text-[#8B7CF6] hover:underline cursor-pointer"
            >
              <span>{{ report.source_review ? '补充仓库并核对源码' : '提交主张并核对源码' }}</span>
              <ArrowRight class="h-3.5 w-3.5" />
            </button>
          </div>

          <div v-if="!report.resume_rewrites.length" class="text-xs text-[#70707C] py-2">
            {{ report.source_review ? '本次没有自动改写建议。' : '完成源码体检后可查看改写建议。' }}
          </div>

          <div v-else class="space-y-5">
            <div
              v-for="(item, idx) in report.resume_rewrites"
              :key="idx"
              class="space-y-2.5 pb-5 border-b border-white/[0.06] last:border-b-0"
            >
              <div class="space-y-1">
                <div class="flex items-center gap-2 text-[11.5px] text-[#F29CA0]">
                  <span class="h-1.5 w-1.5 rounded-full bg-[#E56B6F]" />
                  <span>原高风险表述 {{ idx + 1 }}</span>
                </div>
                <p class="text-[13px] text-[#D4D4DC] leading-relaxed pl-3.5">{{ item.original }}</p>
                <p class="text-xs text-[#E7C178] pl-3.5">诊断说明：{{ item.issue }}</p>
              </div>

              <div class="border-l-2 border-[#4FBC8D] bg-[#141417] px-3.5 py-2.5 space-y-1.5">
                <div class="flex items-center justify-between">
                  <span class="text-[11px] font-medium text-[#7DD4AE]">推荐防追问改写</span>
                  <button
                    @click="copySuggestion(item.suggestion, idx)"
                    class="inline-flex items-center gap-1 rounded px-2 py-0.5 text-[11px] text-[#9898A3] hover:bg-white/[0.06] hover:text-[#EAEAEF] cursor-pointer"
                  >
                    <Check v-if="copiedIdx === idx" class="h-3 w-3 text-[#4FBC8D]" />
                    <Copy v-else class="h-3 w-3" />
                    <span>{{ copiedIdx === idx ? '已复制' : '复制改写' }}</span>
                  </button>
                </div>
                <p class="text-[13px] text-[#EAEAEF] leading-relaxed">{{ item.suggestion }}</p>
              </div>
            </div>
          </div>
        </section>

        <!-- Section 2: Academic Hairline 8-Domain Table -->
        <section class="space-y-3">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h2 class="text-[14.5px] font-semibold text-[#EAEAEF]">二、BORA 3.0 八维工程能力账本</h2>
            <span class="text-[11px] text-[#62626D]">独立记录只计每道复测题首次提交且无提示、完成判分的结果</span>
          </div>

          <div class="overflow-x-auto border-y border-white/[0.08]">
            <table class="w-full min-w-[680px] text-left text-[12px]">
              <thead>
                <tr class="border-b border-white/[0.07] text-[11px] text-[#70707C] whitespace-nowrap">
                  <th class="py-2.5 pr-4 font-medium">工程能力域</th>
                  <th class="py-2.5 px-3 font-medium">成长轨</th>
                  <th class="py-2.5 px-3 font-medium">认证后验（90% 置信区间）</th>
                  <th class="py-2.5 px-3 font-medium">序贯检验值</th>
                  <th class="py-2.5 px-3 font-medium">洁净通过</th>
                  <th class="py-2.5 pl-3 font-medium">状态</th>
                </tr>
              </thead>
              <tbody class="divide-y divide-white/[0.05]">
                <tr v-for="(track, sid) in report.bora.skill_tracks" :key="sid" class="hover:bg-white/[0.015] whitespace-nowrap">
                  <td class="py-2.5 pr-4 font-medium text-[#EAEAEF]">{{ track.label }}</td>
                  <td class="py-2.5 px-3 font-mono tabular-nums text-[#C4B5FD]">{{ Math.round(track.coaching_score * 100) }}%</td>
                  <td class="py-2.5 px-3 font-mono tabular-nums text-[#D4D4DC]">
                    {{ Math.round(track.cert_mean * 100) }}%
                    <span class="text-[#62626D]">
                      [{{ Math.round(track.cert_ci[0] * 100) }}%, {{ Math.round(track.cert_ci[1] * 100) }}%]
                    </span>
                  </td>
                  <td class="py-2.5 px-3 font-mono tabular-nums text-[#9898A3]">
                    {{ track.sprt_llr > 0 ? '+' : '' }}{{ track.sprt_llr }}
                  </td>
                  <td class="py-2.5 px-3 font-mono tabular-nums text-[#A4A4AF]">
                    {{ track.clean_correct }}/{{ track.clean_correct + track.clean_incorrect }}
                    <span v-if="track.contaminated_count > 0" class="font-sans text-[11px] text-[#E7C178] ml-1">
                      拦截 {{ track.contaminated_count }}
                    </span>
                  </td>
                  <td class="py-2.5 pl-3">
                    <span class="inline-flex items-center gap-1.5 text-[11.5px]" :style="{ color: trackStatusLabel(track.status).text }">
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
