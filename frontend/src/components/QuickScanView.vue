<script setup lang="ts">
import { ref, onMounted } from 'vue'
import {
  Sparkles,
  ShieldAlert,
  Ghost,
  EyeOff,
  CheckCircle2,
  GitBranch,
  ArrowRight,
  Code2,
  Search,
  Loader2,
  Network,
  FlaskConical,
  Upload,
  FileText,
} from 'lucide-vue-next'
import { api, type DemoPreset, type QuickScanResult } from '../api'

const props = defineProps<{
  scanResult: QuickScanResult | null
  missionId: string
}>()

const emit = defineEmits<{
  (e: 'scanned', result: QuickScanResult): void
  (e: 'open-probe', probeIndex: number): void
  (e: 'navigate', tab: string): void
}>()

const demos = ref<DemoPreset[]>([])
const selectedDemo = ref<string | null>('demo-agent-platform')
const resumeText = ref('')
const repoUrl = ref('')
const loading = ref(false)
const uploading = ref(false)
const uploadedFileName = ref('')
const errorMsg = ref('')

onMounted(async () => {
  try {
    demos.value = await api.listDemos()
    if (demos.value.length > 0 && !resumeText.value) {
      applyDemo(demos.value[0])
    }
  } catch (err: any) {
    errorMsg.value = err?.message || '无法加载内置示例'
  }
})

function applyDemo(demo: DemoPreset) {
  selectedDemo.value = demo.id
  resumeText.value = demo.default_resume
  repoUrl.value = demo.repo_url
  uploadedFileName.value = ''
}

function switchCustomRepo() {
  selectedDemo.value = null
  repoUrl.value = ''
}

async function handleFileUpload(e: Event) {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  uploading.value = true
  errorMsg.value = ''
  try {
    const parsed = await api.uploadResume(file)
    resumeText.value = parsed.extracted_claims.map((c) => `- ${c}`).join('\n') || parsed.text
    uploadedFileName.value = `${parsed.filename} (${parsed.char_count} 字 · ${parsed.parser})`
  } catch (err: any) {
    errorMsg.value = err?.message || '简历解析失败，请确认文件未加密且不超过 5 MB'
  } finally {
    uploading.value = false
    input.value = ''
  }
}

async function runScan() {
  if (!resumeText.value.trim()) {
    errorMsg.value = '请先粘贴项目经历、上传 PDF/DOCX 简历或选择一个内置样例'
    return
  }
  loading.value = true
  errorMsg.value = ''
  try {
    const res = await api.quickScan({
      resume_text: resumeText.value,
      repo_url: selectedDemo.value ? '' : repoUrl.value.trim(),
      demo_preset: selectedDemo.value,
      mission_id: props.missionId || null,
    })
    emit('scanned', res)
  } catch (err: any) {
    errorMsg.value = err?.message || '体检失败，请检查仓库地址是否为公开 GitHub/AtomGit 仓库'
  } finally {
    loading.value = false
  }
}

const riskBadge: Record<string, { label: string; cls: string }> = {
  ghost_claim: { label: '幽灵主张', cls: 'bg-rose-500/15 text-rose-300 border-rose-500/30' },
  paper_armor: { label: '纸面防御', cls: 'bg-amber-500/15 text-amber-300 border-amber-500/30' },
  vibe_blindspot: { label: 'AI 生成盲区', cls: 'bg-violet-500/15 text-violet-300 border-violet-500/30' },
  verified_implementation: { label: '实现已锚定', cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30' },
  insufficient_evidence: { label: '待补证据', cls: 'bg-slate-500/15 text-slate-300 border-slate-500/30' },
}
</script>

<template>
  <div class="space-y-6">
    <!-- Hero Banner -->
    <div class="relative overflow-hidden rounded-2xl border border-slate-800/80 bg-gradient-to-br from-[#111827] via-[#0F172A] to-[#0B1120] p-6 lg:p-8 shadow-2xl">
      <div class="pointer-events-none absolute -top-24 -right-24 h-64 w-64 rounded-full bg-indigo-500/15 blur-3xl"></div>
      <div class="pointer-events-none absolute -bottom-24 left-1/3 h-64 w-64 rounded-full bg-cyan-500/10 blur-3xl"></div>

      <div class="relative flex flex-col gap-5 lg:flex-row lg:items-end lg:justify-between">
        <div class="max-w-2xl space-y-2.5">
          <div class="inline-flex items-center gap-2 rounded-full border border-indigo-500/30 bg-indigo-500/10 px-3 py-1 text-xs font-medium text-indigo-300">
            <Sparkles class="h-3.5 w-3.5" />
            <span>60 秒简历与源码穿透体检 · 全仓双语 LLM+AST 代码图谱</span>
          </div>
          <h1 class="text-2xl font-bold tracking-tight text-white lg:text-3xl">
            代码真实存在，不代表面试能抗住深挖
          </h1>
          <p class="text-sm leading-relaxed text-slate-400">
            直接上传 PDF/DOCX 简历或粘贴项目经历 + 公开仓库，ProofPilot 持久化建档并秒级揪出
            <span class="text-rose-300 font-medium">幽灵主张</span>、<span class="text-amber-300 font-medium">纸面防御</span> 与
            <span class="text-violet-300 font-medium">AI 生成盲区</span>，自动构造语法级 AST 红绿 Diff 反事实追问。
          </p>
        </div>
        <div class="flex flex-wrap gap-2">
          <button
            v-for="demo in demos"
            :key="demo.id"
            @click="applyDemo(demo)"
            class="inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition cursor-pointer"
            :class="
              selectedDemo === demo.id
                ? 'border-cyan-400/50 bg-cyan-500/15 text-cyan-200'
                : 'border-slate-700/80 bg-slate-900/70 text-slate-300 hover:border-slate-600'
            "
          >
            <GitBranch class="h-3.5 w-3.5" />
            <span>{{ demo.id === 'demo-agent-platform' ? '样例 1: Agent 订单平台' : '样例 2: HTTP 超时内核' }}</span>
          </button>
          <button
            @click="switchCustomRepo"
            class="inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition cursor-pointer"
            :class="
              selectedDemo === null
                ? 'border-indigo-400/50 bg-indigo-500/15 text-indigo-200'
                : 'border-slate-700/80 bg-slate-900/70 text-slate-400 hover:border-slate-600'
            "
          >
            <Code2 class="h-3.5 w-3.5" />
            <span>输入我的 GitHub / AtomGit 仓库</span>
          </button>
        </div>
      </div>

      <!-- Input Panel -->
      <div class="relative mt-6 grid gap-4 lg:grid-cols-12">
        <div class="lg:col-span-7 space-y-2">
          <div class="flex items-center justify-between gap-2">
            <label class="text-xs font-medium text-slate-300">项目经历 / 简历核心主张（支持纯中文行为描述）</label>
            <label
              class="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900/90 px-2.5 py-1 text-[11px] font-medium text-cyan-300 hover:border-cyan-500/50 cursor-pointer"
            >
              <Loader2 v-if="uploading" class="h-3.5 w-3.5 animate-spin" />
              <Upload v-else class="h-3.5 w-3.5" />
              <span>{{ uploading ? '解析简历中...' : '上传 PDF / DOCX / MD 简历' }}</span>
              <input type="file" accept=".pdf,.docx,.md,.txt,.log" class="hidden" @change="handleFileUpload" />
            </label>
          </div>
          <div v-if="uploadedFileName" class="inline-flex items-center gap-1.5 rounded-md bg-emerald-500/10 border border-emerald-500/30 px-2.5 py-1 text-[11px] text-emerald-300">
            <FileText class="h-3.5 w-3.5" />
            <span>已解析简历：{{ uploadedFileName }}</span>
          </div>
          <textarea
            v-model="resumeText"
            rows="4"
            placeholder="- 基于 FastAPI + PostgreSQL 实现幂等任务提交，并发下防止重复副作用..."
            class="w-full rounded-xl border border-slate-700/80 bg-[#090C12]/90 px-4 py-3 text-sm text-slate-100 placeholder-slate-500 focus:border-indigo-500 focus:outline-none focus:ring-1 focus:ring-indigo-500/50"
          />
        </div>
        <div class="lg:col-span-5 flex flex-col justify-between gap-3">
          <div class="space-y-1.5">
            <label class="text-xs font-medium text-slate-300">
              目标开源仓库 URL
              <span v-if="selectedDemo" class="ml-1.5 text-cyan-400">(当前使用离线极速内置快照)</span>
            </label>
            <input
              v-model="repoUrl"
              :disabled="!!selectedDemo"
              placeholder="https://github.com/owner/repo 或 https://atomgit.com/owner/repo"
              class="w-full rounded-xl border border-slate-700/80 bg-[#090C12]/90 px-3.5 py-2.5 text-sm font-mono text-slate-200 placeholder-slate-500 focus:border-indigo-500 focus:outline-none disabled:opacity-65"
            />
          </div>

          <div class="flex items-center justify-between gap-3">
            <p v-if="errorMsg" class="text-xs text-rose-400">{{ errorMsg }}</p>
            <p v-else class="text-xs text-slate-500">结果自动持久化到当前任务 · 刷新不丢失</p>
            <button
              @click="runScan"
              :disabled="loading"
              class="inline-flex shrink-0 items-center gap-2 rounded-xl bg-gradient-to-r from-indigo-500 to-cyan-500 px-5 py-2.5 text-sm font-semibold text-white shadow-lg shadow-indigo-500/20 transition hover:brightness-110 disabled:opacity-50 cursor-pointer"
            >
              <Loader2 v-if="loading" class="h-4 w-4 animate-spin" />
              <Search v-else class="h-4 w-4" />
              <span>{{ loading ? 'LLM+AST 扫描中...' : '立即穿透体检' }}</span>
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- Results Section -->
    <template v-if="props.scanResult">
      <div class="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div class="rounded-xl border border-rose-500/25 bg-[#101521] p-4">
          <div class="flex items-center justify-between text-xs text-rose-300">
            <span>幽灵主张 (Ghost Claims)</span>
            <Ghost class="h-4 w-4" />
          </div>
          <div class="mt-2 text-2xl font-bold text-white font-mono">{{ props.scanResult.risk_summary.ghost_claim }}</div>
          <p class="mt-1 text-xs text-slate-400">无源码或缺乏压测基准的量化宣称</p>
        </div>
        <div class="rounded-xl border border-amber-500/25 bg-[#101521] p-4">
          <div class="flex items-center justify-between text-xs text-amber-300">
            <span>纸面防御 (Paper Armor)</span>
            <ShieldAlert class="h-4 w-4" />
          </div>
          <div class="mt-2 text-2xl font-bold text-white font-mono">{{ props.scanResult.risk_summary.paper_armor }}</div>
          <p class="mt-1 text-xs text-slate-400">存在吞异常/黑名单过滤等高危边界</p>
        </div>
        <div class="rounded-xl border border-violet-500/25 bg-[#101521] p-4">
          <div class="flex items-center justify-between text-xs text-violet-300">
            <span>AST 反事实 Diff 追问</span>
            <EyeOff class="h-4 w-4" />
          </div>
          <div class="mt-2 text-2xl font-bold text-white font-mono">{{ props.scanResult.counterfactual_probes.length }}</div>
          <p class="mt-1 text-xs text-slate-400">由 AST NodeTransformer 合法变异生成</p>
        </div>
        <div class="rounded-xl border border-emerald-500/25 bg-[#101521] p-4">
          <div class="flex items-center justify-between text-xs text-emerald-300">
            <span>实现已锚定</span>
            <CheckCircle2 class="h-4 w-4" />
          </div>
          <div class="mt-2 text-2xl font-bold text-white font-mono">{{ props.scanResult.risk_summary.verified_implementation }}</div>
          <p class="mt-1 text-xs text-slate-400">commit <span class="font-mono text-slate-300">{{ props.scanResult.commit.slice(0, 8) }}</span></p>
        </div>
      </div>

      <div class="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-indigo-500/25 bg-indigo-500/10 px-4 py-3">
        <div class="text-sm text-indigo-100">
          已为 <span class="font-semibold">{{ props.scanResult.repository }}</span> 构建
          <span class="font-mono text-cyan-300">{{ props.scanResult.evidence_graph.nodes.length }}</span> 个图谱节点与
          <span class="font-mono text-cyan-300">{{ props.scanResult.counterfactual_probes.length }}</span> 道反事实代码 Diff 追问
        </div>
        <div class="flex flex-wrap gap-2">
          <button
            @click="emit('open-probe', 0)"
            class="inline-flex items-center gap-1.5 rounded-lg bg-indigo-500 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-indigo-400 transition cursor-pointer"
          >
            <span>进入多轮反事实面试</span>
            <ArrowRight class="h-3.5 w-3.5" />
          </button>
          <button
            @click="emit('navigate', 'graph')"
            class="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 hover:border-slate-500 transition cursor-pointer"
          >
            <Network class="h-3.5 w-3.5 text-cyan-400" />
            <span>探索证据图谱</span>
          </button>
          <button
            @click="emit('navigate', 'labs')"
            class="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 hover:border-slate-500 transition cursor-pointer"
          >
            <FlaskConical class="h-3.5 w-3.5 text-emerald-400" />
            <span>进入 4×4 Mini-Agent 实验台</span>
          </button>
        </div>
      </div>

      <div class="space-y-4">
        <div
          v-for="(audit, idx) in props.scanResult.audits"
          :key="idx"
          class="rounded-2xl border border-slate-800/90 bg-[#101521] p-5 transition hover:border-slate-700"
        >
          <div class="flex flex-wrap items-start justify-between gap-3">
            <div class="space-y-1">
              <div class="flex items-center gap-2">
                <span
                  class="rounded-md border px-2 py-0.5 text-xs font-semibold"
                  :class="riskBadge[audit.risk_type]?.cls || riskBadge.insufficient_evidence.cls"
                >
                  {{ riskBadge[audit.risk_type]?.label || audit.risk_type }}
                </span>
                <span class="text-sm font-semibold text-white">{{ audit.headline }}</span>
              </div>
              <p class="text-xs text-slate-400">原主张：{{ audit.claim }}</p>
            </div>
            <div v-if="audit.expanded_terms.length" class="flex flex-wrap gap-1">
              <span
                v-for="term in audit.expanded_terms.slice(0, 6)"
                :key="term"
                class="rounded bg-slate-800/80 px-1.5 py-0.5 text-[11px] font-mono text-slate-400"
              >
                {{ term }}
              </span>
            </div>
          </div>

          <ul class="mt-3 space-y-1.5 text-sm text-slate-300">
            <li v-for="(f, fi) in audit.findings" :key="fi" class="flex items-start gap-2">
              <span class="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-cyan-400"></span>
              <span>{{ f }}</span>
            </li>
          </ul>

          <div v-if="audit.evidence.length" class="mt-4 rounded-xl border border-slate-800 bg-[#090C12] overflow-hidden">
            <div class="flex items-center justify-between border-b border-slate-800/80 bg-slate-900/60 px-3.5 py-2 text-xs">
              <span class="font-mono text-cyan-300">
                {{ audit.evidence[0].path }} :: {{ audit.evidence[0].symbol }}
                <span class="text-slate-500">L{{ audit.evidence[0].line_start }}-L{{ audit.evidence[0].line_end }}</span>
              </span>
              <span class="text-slate-400">圈复杂度 {{ audit.evidence[0].complexity ?? 1 }}</span>
            </div>
            <pre class="overflow-x-auto p-3.5 text-xs leading-relaxed text-slate-300"><code>{{ audit.evidence[0].excerpt }}</code></pre>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>
