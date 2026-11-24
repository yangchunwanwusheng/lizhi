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
    // ignore clipboard block
  }
}

function statusPill(status: string) {
  if (status === 'certified') return { text: '已独立认证', dot: 'bg-[#34D399]', cls: 'text-[#6EE7B7]' }
  if (status === 'needs_remediation') return { text: '待修复巩固', dot: 'bg-[#F43F5E]', cls: 'text-[#FDA4AF]' }
  if (status === 'in_progress') return { text: '验证累积中', dot: 'bg-[#EAB308]', cls: 'text-[#FDE047]' }
  return { text: '未观测', dot: 'bg-[#52525B]', cls: 'text-[#71717A]' }
}
</script>

<template>
  <div class="space-y-6">
    <!-- Linear Page Header -->
    <div class="flex flex-wrap items-end justify-between gap-4 pb-4 border-b border-white/[0.07]">
      <div class="space-y-1">
        <h1 class="text-[19px] font-semibold tracking-tight text-[#ECECEF]">工程能力认证报告 & 简历改写建议</h1>
        <p class="text-[13px] text-[#8E8E98]">
          汇总 AST 取证、多轮反事实面试、真沙盒复测与 BORA 3.0 SPRT 账本，导出可交付作品集证据包。
        </p>
      </div>

      <div class="flex flex-wrap items-center gap-2">
        <button
          @click="loadReport"
          :disabled="loading"
          class="inline-flex items-center gap-1.5 rounded-md border border-white/[0.08] bg-[#161618] px-2.5 py-1.5 text-xs text-[#D4D4D8] hover:border-white/[0.16] cursor-pointer"
        >
          <Loader2 v-if="loading" class="h-3.5 w-3.5 animate-spin" />
          <RefreshCw v-else class="h-3.5 w-3.5" />
          <span>刷新</span>
        </button>
        <button
          @click="exportJson"
          :disabled="!report"
          class="inline-flex items-center gap-1.5 rounded-md border border-white/[0.09] bg-[#1C1C20] px-3 py-1.5 text-xs text-[#ECECEF] hover:bg-white/[0.09] disabled:opacity-50 cursor-pointer"
        >
          <FileJson class="h-3.5 w-3.5 text-[#9D8DF8]" />
          <span>导出 JSON</span>
        </button>
        <button
          @click="exportMarkdown"
          :disabled="!report"
          class="inline-flex items-center gap-1.5 rounded-md bg-[#ECECEF] px-3.5 py-1.5 text-xs font-semibold text-[#0E0E10] hover:bg-white disabled:opacity-50 cursor-pointer"
        >
          <Download class="h-3.5 w-3.5" />
          <span>导出 Markdown 报告</span>
        </button>
      </div>
    </div>

    <div v-if="errorMsg" class="rounded-lg border border-[#F43F5E]/30 bg-[#F43F5E]/10 p-4 text-xs text-[#FDA4AF]">
      {{ errorMsg }}
    </div>

    <template v-if="report">
      <!-- 4-Cell Hairline KPI Strip -->
      <div class="grid sm:grid-cols-2 lg:grid-cols-4 rounded-lg border border-white/[0.08] bg-[#161618] divide-y sm:divide-y-0 sm:divide-x divide-white/[0.07]">
        <div class="p-4 space-y-1">
          <div class="text-xs text-[#8E8E98]">独立认证通过技能</div>
          <div class="text-2xl font-semibold font-mono tabular-nums text-[#34D399]">
            {{ report.summary.certified_skills.length }}
            <span class="text-xs font-normal text-[#63636C]">/ 8</span>
          </div>
          <div class="text-[11px] text-[#63636C] truncate">
            {{ report.summary.certified_skills.length ? report.summary.certified_skills.join(' · ') : '完成 3 道独立复测即可点亮' }}
          </div>
        </div>

        <div class="p-4 space-y-1">
          <div class="text-xs text-[#8E8E98]">反事实 Diff 面试轮次</div>
          <div class="text-2xl font-semibold font-mono tabular-nums text-[#ECECEF]">{{ report.summary.counterfactual_rounds }}</div>
          <div class="text-[11px] text-[#63636C]">架构对照评估 {{ report.summary.reference_comparisons }} 次</div>
        </div>

        <div class="p-4 space-y-1">
          <div class="text-xs text-[#8E8E98]">Critic 拦截伪缺口</div>
          <div class="text-2xl font-semibold font-mono tabular-nums text-[#C4B5FD]">{{ report.summary.false_gaps_intercepted }}</div>
          <div class="text-[11px] text-[#63636C]">避免错误假设误杀候选人</div>
        </div>

        <div class="p-4 space-y-1">
          <div class="text-xs text-[#8E8E98]">真沙盒通过 / 总提交</div>
          <div class="text-2xl font-semibold font-mono tabular-nums text-[#ECECEF]">
            {{ report.summary.sandbox_passed }}
            <span class="text-xs font-normal text-[#63636C]">/ {{ report.summary.sandbox_attempts }}</span>
          </div>
          <div class="text-[11px] text-[#63636C]">无网络受限隔离 Python 沙盒</div>
        </div>
      </div>

      <!-- Actionable Resume Rewrite Cards -->
      <div class="space-y-3">
        <div class="flex items-center justify-between">
          <h2 class="text-sm font-medium text-[#ECECEF]">高风险简历表述 → 证据级防追问改写建议</h2>
          <button
            v-if="!report.resume_rewrites.length"
            @click="emit('navigate', 'quickscan')"
            class="inline-flex items-center gap-1 text-xs text-[#9D8DF8] hover:underline cursor-pointer"
          >
            <span>先运行极速体检</span>
            <ArrowRight class="h-3.5 w-3.5" />
          </button>
        </div>

        <div v-if="!report.resume_rewrites.length" class="rounded-lg border border-white/[0.08] bg-[#161618] p-4 text-xs text-[#71717A]">
          暂无高风险表述或尚未运行 60 秒极速体检。
        </div>

        <div v-else class="grid gap-3 md:grid-cols-2">
          <div
            v-for="(item, idx) in report.resume_rewrites"
            :key="idx"
            class="rounded-lg border border-white/[0.08] bg-[#161618] p-4 space-y-3"
          >
            <div class="space-y-1.5">
              <span class="inline-flex items-center gap-1.5 rounded border border-white/[0.08] bg-[#1C1C20] px-1.5 py-0.5 text-[10px] text-[#FDA4AF]">
                <span class="h-1.5 w-1.5 rounded-full bg-[#F43F5E]"></span> 原始高风险主张
              </span>
              <p class="text-xs text-[#D4D4D8] leading-relaxed">{{ item.original }}</p>
              <p class="text-[11px] text-[#EAB308]">诊断：{{ item.issue }}</p>
            </div>
            <div class="rounded-md border border-white/[0.07] border-l-2 border-l-[#34D399] bg-[#111113] p-3 space-y-2">
              <div class="flex items-center justify-between">
                <span class="text-[10px] font-mono text-[#34D399]">RECOMMENDED REWRITE</span>
                <button
                  @click="copySuggestion(item.suggestion, idx)"
                  class="inline-flex items-center gap-1 rounded border border-white/[0.08] bg-[#1C1C20] px-2 py-0.5 text-[10px] text-[#D4D4D8] hover:text-white cursor-pointer"
                >
                  <Check v-if="copiedIdx === idx" class="h-3 w-3 text-[#34D399]" />
                  <Copy v-else class="h-3 w-3" />
                  <span>{{ copiedIdx === idx ? '已复制' : '复制' }}</span>
                </button>
              </div>
              <p class="text-xs text-[#ECECEF] leading-relaxed">{{ item.suggestion }}</p>
            </div>
          </div>
        </div>
      </div>

      <!-- 8-Domain BORA 3.0 Mastery Table -->
      <div class="rounded-lg border border-white/[0.08] bg-[#161618] overflow-hidden">
        <div class="flex items-center justify-between border-b border-white/[0.07] px-4 py-3">
          <h3 class="text-[13.5px] font-medium text-[#ECECEF]">BORA 3.0 八维双轨能力账本</h3>
          <span class="font-mono text-[10px] text-[#63636C]">Wald SPRT α=0.10 · β=0.12</span>
        </div>

        <div class="overflow-x-auto">
          <table class="w-full text-left text-xs">
            <thead>
              <tr class="border-b border-white/[0.06] bg-[#121214] text-[11px] text-[#71717A]">
                <th class="py-2.5 px-4 font-medium">工程能力域</th>
                <th class="py-2.5 px-3 font-medium">成长轨</th>
                <th class="py-2.5 px-3 font-medium">洁净认证后验 (90% CI)</th>
                <th class="py-2.5 px-3 font-medium">SPRT LLR</th>
                <th class="py-2.5 px-3 font-medium">洁净 / 污染</th>
                <th class="py-2.5 px-4 font-medium">状态</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-white/[0.05]">
              <tr v-for="(track, sid) in report.bora.skill_tracks" :key="sid" class="hover:bg-white/[0.02]">
                <td class="py-2.5 px-4 font-medium text-[#ECECEF]">{{ track.label }}</td>
                <td class="py-2.5 px-3 font-mono tabular-nums text-[#C4B5FD]">{{ Math.round(track.coaching_score * 100) }}%</td>
                <td class="py-2.5 px-3 font-mono tabular-nums text-[#D4D4D8]">
                  {{ Math.round(track.cert_mean * 100) }}%
                  <span class="text-[#63636C]">
                    [{{ Math.round(track.cert_ci[0] * 100) }}%, {{ Math.round(track.cert_ci[1] * 100) }}%]
                  </span>
                </td>
                <td class="py-2.5 px-3 font-mono tabular-nums text-[#A1A1AA]">
                  {{ track.sprt_llr > 0 ? '+' : '' }}{{ track.sprt_llr }}
                </td>
                <td class="py-2.5 px-3 font-mono tabular-nums text-[#A1A1AA]">
                  {{ track.clean_correct }}/{{ track.clean_correct + track.clean_incorrect }}
                  <span v-if="track.contaminated_count > 0" class="text-[#EAB308] ml-1">(拦{{ track.contaminated_count }})</span>
                </td>
                <td class="py-2.5 px-4">
                  <span class="inline-flex items-center gap-1.5 rounded border border-white/[0.07] bg-[#1C1C20] px-2 py-0.5 text-[10px]" :class="statusPill(track.status).cls">
                    <span class="h-1.5 w-1.5 rounded-full" :class="statusPill(track.status).dot"></span>
                    {{ statusPill(track.status).text }}
                  </span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </template>
  </div>
</template>
