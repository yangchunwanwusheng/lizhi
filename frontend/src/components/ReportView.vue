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
}>()

const report = ref<StudioReport | null>(null)
const loading = ref(false)
const errorMsg = ref('')
const copiedIdx = ref<number | null>(null)

async function loadReport() {
  if (!props.missionId) return
  loading.value = true
  errorMsg.value = ''
  try {
    report.value = await api.getStudioReport(props.missionId)
  } catch (err: any) {
    errorMsg.value = err?.message || '无法生成能力与改写报告'
  } finally {
    loading.value = false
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

        <!-- Section 1: Obsidian Callout Resume Rewrites -->
        <section class="space-y-4">
          <div class="flex items-center justify-between">
            <h2 class="text-[14.5px] font-semibold text-[#EAEAEF]">一、高风险简历表述与防追问改写建议</h2>
            <button
              v-if="!report.resume_rewrites.length"
              @click="emit('navigate', 'quickscan')"
              class="inline-flex items-center gap-1 text-xs text-[#8B7CF6] hover:underline cursor-pointer"
            >
              <span>先运行体检生成改写建议</span>
              <ArrowRight class="h-3.5 w-3.5" />
            </button>
          </div>

          <div v-if="!report.resume_rewrites.length" class="text-xs text-[#70707C] py-2">
            当前暂无高风险表述或尚未运行「简历与源码体检」。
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
            <span class="text-[11px] text-[#62626D]">序贯认证检验（误认率 ≤ 10%）</span>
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
