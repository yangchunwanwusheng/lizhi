<script setup lang="ts">
import { ref, onMounted, watch } from 'vue'
import {
  FileCheck2,
  Download,
  Copy,
  Check,
  RefreshCw,
  Award,
  ShieldCheck,
  FlaskConical,
  GitCompare,
  Sparkles,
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
  if (status === 'certified') return { text: '已独立认证', cls: 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300' }
  if (status === 'needs_remediation') return { text: '待修复巩固', cls: 'border-rose-500/40 bg-rose-500/15 text-rose-300' }
  if (status === 'in_progress') return { text: '验证累积中', cls: 'border-cyan-500/40 bg-cyan-500/15 text-cyan-300' }
  return { text: '未观测', cls: 'border-slate-700 bg-slate-800/70 text-slate-400' }
}
</script>

<template>
  <div class="space-y-6">
    <!-- Top Executive Banner -->
    <div class="rounded-2xl border border-slate-800 bg-[#101521] p-5 flex flex-wrap items-center justify-between gap-4">
      <div class="space-y-1">
        <div class="flex items-center gap-2 text-base font-bold text-white">
          <FileCheck2 class="h-5 w-5 text-emerald-400" />
          <span>工程能力认证报告 & 简历防追问改写建议</span>
        </div>
        <p class="text-xs text-slate-400">
          汇总 60 秒 AST 取证、多轮反事实 Diff 面试、Mini-Agent 真沙盒复测、openJiuwen 架构对照与 BORA 3.0 SPRT 认证证据，一键导出可交付作品集 / 面试复盘报告。
        </p>
      </div>

      <div class="flex flex-wrap items-center gap-2">
        <button
          @click="loadReport"
          :disabled="loading"
          class="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-900 px-3 py-2 text-xs font-medium text-slate-200 hover:bg-slate-800 cursor-pointer"
        >
          <Loader2 v-if="loading" class="h-3.5 w-3.5 animate-spin" />
          <RefreshCw v-else class="h-3.5 w-3.5" />
          <span>刷新</span>
        </button>
        <button
          @click="exportJson"
          :disabled="!report"
          class="inline-flex items-center gap-1.5 rounded-xl border border-indigo-500/35 bg-indigo-500/10 px-3.5 py-2 text-xs font-semibold text-indigo-200 hover:bg-indigo-500/20 disabled:opacity-50 cursor-pointer"
        >
          <FileJson class="h-3.5 w-3.5" />
          <span>导出 JSON 证据包</span>
        </button>
        <button
          @click="exportMarkdown"
          :disabled="!report"
          class="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-emerald-400 to-cyan-400 px-4 py-2 text-xs font-semibold text-slate-950 hover:brightness-110 disabled:opacity-50 cursor-pointer"
        >
          <Download class="h-3.5 w-3.5" />
          <span>导出 Markdown 报告</span>
        </button>
      </div>
    </div>

    <div v-if="errorMsg" class="rounded-xl border border-rose-500/30 bg-rose-500/10 p-4 text-xs text-rose-300">
      {{ errorMsg }}
    </div>

    <template v-if="report">
      <!-- KPI Strip -->
      <div class="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div class="rounded-2xl border border-emerald-500/30 bg-[#101521] p-4 space-y-1.5">
          <div class="flex items-center justify-between text-xs text-slate-400">
            <span>独立认证通过技能</span>
            <Award class="h-4 w-4 text-emerald-400" />
          </div>
          <div class="text-2xl font-bold font-mono text-emerald-300">
            {{ report.summary.certified_skills.length }}
            <span class="text-xs font-normal text-slate-500">/ 8</span>
          </div>
          <div class="text-[11px] text-slate-400 truncate">
            {{ report.summary.certified_skills.length ? report.summary.certified_skills.join(' · ') : '在实验台完成 3 道独立复测即可点亮' }}
          </div>
        </div>

        <div class="rounded-2xl border border-indigo-500/30 bg-[#101521] p-4 space-y-1.5">
          <div class="flex items-center justify-between text-xs text-slate-400">
            <span>反事实 Diff 追问轮次</span>
            <GitCompare class="h-4 w-4 text-indigo-400" />
          </div>
          <div class="text-2xl font-bold font-mono text-indigo-300">{{ report.summary.counterfactual_rounds }}</div>
          <div class="text-[11px] text-slate-400">架构对照评估 {{ report.summary.reference_comparisons }} 次</div>
        </div>

        <div class="rounded-2xl border border-cyan-500/30 bg-[#101521] p-4 space-y-1.5">
          <div class="flex items-center justify-between text-xs text-slate-400">
            <span>Critic 拦截伪缺口</span>
            <ShieldCheck class="h-4 w-4 text-cyan-400" />
          </div>
          <div class="text-2xl font-bold font-mono text-cyan-300">{{ report.summary.false_gaps_intercepted }}</div>
          <div class="text-[11px] text-slate-400">保护候选人免受错误假设误杀</div>
        </div>

        <div class="rounded-2xl border border-amber-500/30 bg-[#101521] p-4 space-y-1.5">
          <div class="flex items-center justify-between text-xs text-slate-400">
            <span>真沙盒通过 / 总运行</span>
            <FlaskConical class="h-4 w-4 text-amber-400" />
          </div>
          <div class="text-2xl font-bold font-mono text-amber-300">
            {{ report.summary.sandbox_passed }}
            <span class="text-xs font-normal text-slate-500">/ {{ report.summary.sandbox_attempts }}</span>
          </div>
          <div class="text-[11px] text-slate-400">无网络受限隔离 Python 沙盒</div>
        </div>
      </div>

      <!-- Resume Rewrite Cards -->
      <div class="rounded-2xl border border-slate-800 bg-[#101521] p-5 space-y-4">
        <div class="flex items-center justify-between">
          <div class="flex items-center gap-2 text-sm font-bold text-white">
            <Sparkles class="h-4 w-4 text-cyan-400" />
            <span>简历高风险表述 → 证据级防追问改写建议</span>
          </div>
          <button
            v-if="!report.resume_rewrites.length"
            @click="emit('navigate', 'quickscan')"
            class="inline-flex items-center gap-1 text-xs font-medium text-cyan-300 hover:underline cursor-pointer"
          >
            <span>先运行 60 秒体检生成改写建议</span>
            <ArrowRight class="h-3.5 w-3.5" />
          </button>
        </div>

        <div v-if="!report.resume_rewrites.length" class="rounded-xl border border-slate-800 bg-[#090C12] p-4 text-xs text-slate-400">
          暂无高风险表述或尚未运行 60 秒极速体检。运行后系统将自动识别幽灵主张、纸面防御与 Vibe Coding 盲区，并给出经得起大厂追问的简历改写方案。
        </div>

        <div v-else class="grid gap-4 md:grid-cols-2">
          <div
            v-for="(item, idx) in report.resume_rewrites"
            :key="idx"
            class="rounded-xl border border-slate-800 bg-[#0B0F17] p-4 space-y-3"
          >
            <div class="space-y-1">
              <span class="rounded bg-rose-500/15 border border-rose-500/30 px-1.5 py-0.5 text-[10px] font-semibold text-rose-300">
                原始高风险主张
              </span>
              <p class="text-xs text-slate-200 leading-relaxed">{{ item.original }}</p>
              <p class="text-[11px] text-amber-300/90">诊断：{{ item.issue }}</p>
            </div>
            <div class="rounded-lg border border-emerald-500/25 bg-emerald-500/10 p-3 space-y-2">
              <div class="flex items-center justify-between">
                <span class="text-[10px] font-semibold text-emerald-300">推荐证据级改写</span>
                <button
                  @click="copySuggestion(item.suggestion, idx)"
                  class="inline-flex items-center gap-1 rounded border border-emerald-500/30 px-2 py-0.5 text-[10px] text-emerald-200 hover:bg-emerald-500/20 cursor-pointer"
                >
                  <Check v-if="copiedIdx === idx" class="h-3 w-3" />
                  <Copy v-else class="h-3 w-3" />
                  <span>{{ copiedIdx === idx ? '已复制' : '复制' }}</span>
                </button>
              </div>
              <p class="text-xs text-emerald-100 leading-relaxed">{{ item.suggestion }}</p>
            </div>
          </div>
        </div>
      </div>

      <!-- 8-Domain BORA 3.0 Dual-Track Mastery Table -->
      <div class="rounded-2xl border border-slate-800 bg-[#101521] p-5 space-y-4">
        <div class="flex items-center justify-between">
          <h3 class="text-sm font-bold text-white">BORA 3.0 八维双轨能力账本（辅导轨 vs 独立认证轨）</h3>
          <span class="font-mono text-[11px] text-slate-400">Wald SPRT α=0.10 · β=0.12</span>
        </div>

        <div class="overflow-x-auto">
          <table class="w-full text-left text-xs">
            <thead>
              <tr class="border-b border-slate-800 text-[11px] text-slate-400">
                <th class="py-2.5 pr-4 font-medium">工程能力域</th>
                <th class="py-2.5 px-3 font-medium">辅导轨</th>
                <th class="py-2.5 px-3 font-medium">洁净认证后验 (90% CI)</th>
                <th class="py-2.5 px-3 font-medium">SPRT LLR</th>
                <th class="py-2.5 px-3 font-medium">洁净 / 污染</th>
                <th class="py-2.5 pl-3 font-medium">状态</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-slate-800/70">
              <tr v-for="(track, sid) in report.bora.skill_tracks" :key="sid" class="hover:bg-slate-800/20">
                <td class="py-2.5 pr-4 font-medium text-slate-100">{{ track.label }}</td>
                <td class="py-2.5 px-3 font-mono text-indigo-300">{{ Math.round(track.coaching_score * 100) }}%</td>
                <td class="py-2.5 px-3 font-mono text-cyan-300">
                  {{ Math.round(track.cert_mean * 100) }}%
                  <span class="text-slate-500">
                    [{{ Math.round(track.cert_ci[0] * 100) }}%, {{ Math.round(track.cert_ci[1] * 100) }}%]
                  </span>
                </td>
                <td class="py-2.5 px-3 font-mono text-slate-200">
                  {{ track.sprt_llr > 0 ? '+' : '' }}{{ track.sprt_llr }}
                </td>
                <td class="py-2.5 px-3 font-mono text-slate-300">
                  {{ track.clean_correct }}/{{ track.clean_correct + track.clean_incorrect }}
                  <span v-if="track.contaminated_count > 0" class="text-amber-300 ml-1">
                    (拦{{ track.contaminated_count }})
                  </span>
                </td>
                <td class="py-2.5 pl-3">
                  <span class="rounded-full border px-2 py-0.5 text-[10px] font-semibold" :class="statusPill(track.status).cls">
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
