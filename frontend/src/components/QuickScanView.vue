<script setup lang="ts">
import { ref, onMounted } from 'vue'
import {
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

const riskMeta: Record<string, { label: string; dot: string; text: string }> = {
  ghost_claim: { label: '幽灵主张', dot: 'bg-[#F43F5E]', text: 'text-[#FDA4AF]' },
  paper_armor: { label: '纸面防御', dot: 'bg-[#EAB308]', text: 'text-[#FDE047]' },
  vibe_blindspot: { label: 'AI 盲区', dot: 'bg-[#9D8DF8]', text: 'text-[#C4B5FD]' },
  verified_implementation: { label: '实现已锚定', dot: 'bg-[#34D399]', text: 'text-[#6EE7B7]' },
  insufficient_evidence: { label: '待补证据', dot: 'bg-[#71717A]', text: 'text-[#A1A1AA]' },
}
</script>

<template>
  <div class="space-y-6">
    <!-- Linear Page Header -->
    <div class="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between pb-4 border-b border-white/[0.07]">
      <div class="space-y-1">
        <h1 class="text-[19px] font-semibold tracking-tight text-[#ECECEF]">
          简历与源码穿透体检
        </h1>
        <p class="text-[13px] text-[#8E8E98]">
          对齐简历主张与真实源码 AST，识别幽灵主张、纸面防御与高复杂度盲区，并自动构造合法红绿 Diff 反事实追问。
        </p>
      </div>

      <!-- Segmented Preset Switcher -->
      <div class="inline-flex flex-wrap items-center gap-1 rounded-md border border-white/[0.08] bg-[#141416] p-0.5 self-start">
        <button
          v-for="demo in demos"
          :key="demo.id"
          @click="applyDemo(demo)"
          class="inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-xs transition cursor-pointer"
          :class="
            selectedDemo === demo.id
              ? 'bg-white/[0.09] text-[#ECECEF] font-medium'
              : 'text-[#8E8E98] hover:text-[#ECECEF]'
          "
        >
          <GitBranch class="h-3 w-3 text-[#71717A]" />
          <span>{{ demo.id === 'demo-agent-platform' ? '样例 1 · Agent 订单' : '样例 2 · HTTP 内核' }}</span>
        </button>
        <button
          @click="switchCustomRepo"
          class="inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-xs transition cursor-pointer"
          :class="
            selectedDemo === null
              ? 'bg-white/[0.09] text-[#ECECEF] font-medium'
              : 'text-[#8E8E98] hover:text-[#ECECEF]'
          "
        >
          <Code2 class="h-3 w-3 text-[#71717A]" />
          <span>自定义仓库</span>
        </button>
      </div>
    </div>

    <!-- Flat Matte Input Workbench Card -->
    <div class="rounded-lg border border-white/[0.08] bg-[#161618] divide-y divide-white/[0.06]">
      <div class="p-4 lg:p-5 grid gap-5 lg:grid-cols-12">
        <div class="lg:col-span-7 space-y-2">
          <div class="flex items-center justify-between gap-2">
            <label class="text-xs font-medium text-[#A1A1AA]">项目经历 / 核心技术主张（支持纯中文描述）</label>
            <label
              class="inline-flex items-center gap-1.5 rounded-md border border-white/[0.09] bg-[#1C1C20] px-2.5 py-1 text-[11px] font-medium text-[#D4D4D8] hover:border-white/[0.18] hover:text-white transition cursor-pointer"
            >
              <Loader2 v-if="uploading" class="h-3 w-3 animate-spin text-[#9D8DF8]" />
              <Upload v-else class="h-3 w-3 text-[#9A9AA3]" />
              <span>{{ uploading ? '解析中...' : '导入 PDF / DOCX / MD' }}</span>
              <input type="file" accept=".pdf,.docx,.md,.txt,.log" class="hidden" @change="handleFileUpload" />
            </label>
          </div>

          <div v-if="uploadedFileName" class="inline-flex items-center gap-1.5 rounded border border-white/[0.08] bg-[#1C1C20] px-2 py-0.5 text-[11px] text-[#34D399]">
            <FileText class="h-3 w-3" />
            <span>{{ uploadedFileName }}</span>
          </div>

          <textarea
            v-model="resumeText"
            rows="4"
            placeholder="- 基于 FastAPI + PostgreSQL 实现幂等任务提交，并发下防止重复副作用..."
            class="w-full rounded-md border border-white/[0.08] bg-[#0B0B0D] px-3.5 py-2.5 text-[13px] leading-relaxed text-[#ECECEF] placeholder-[#52525B] focus:border-[#7C6AF6]/70 focus:outline-none"
          />
        </div>

        <div class="lg:col-span-5 flex flex-col justify-between gap-4">
          <div class="space-y-2">
            <label class="text-xs font-medium text-[#A1A1AA] flex items-center justify-between">
              <span>开源仓库地址</span>
              <span v-if="selectedDemo" class="font-mono text-[10px] text-[#71717A]">内置快照模式</span>
            </label>
            <input
              v-model="repoUrl"
              :disabled="!!selectedDemo"
              placeholder="https://github.com/owner/repo"
              class="w-full rounded-md border border-white/[0.08] bg-[#0B0B0D] px-3 py-2 text-xs font-mono text-[#D4D4D8] placeholder-[#52525B] focus:border-[#7C6AF6]/70 focus:outline-none disabled:opacity-60"
            />
            <p class="text-[11px] text-[#63636C] leading-relaxed">
              使用 LLM 双语分解 + Python AST 完整语义块索引，结果自动持久化至当前任务的 SQLite 账本。
            </p>
          </div>

          <div class="flex items-center justify-between gap-3">
            <span v-if="errorMsg" class="text-xs text-[#F43F5E]">{{ errorMsg }}</span>
            <span v-else class="font-mono text-[11px] text-[#52525B]">autosave · sqlite</span>
            <button
              @click="runScan"
              :disabled="loading"
              class="inline-flex shrink-0 items-center gap-1.5 rounded-md bg-[#ECECEF] px-4 py-2 text-xs font-semibold text-[#0E0E10] hover:bg-white disabled:opacity-50 transition cursor-pointer"
            >
              <Loader2 v-if="loading" class="h-3.5 w-3.5 animate-spin" />
              <Search v-else class="h-3.5 w-3.5" />
              <span>{{ loading ? '扫描分析中...' : '立即穿透体检' }}</span>
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- Results Section -->
    <template v-if="props.scanResult">
      <!-- Linear Hairline 4-Cell Summary Strip -->
      <div class="grid sm:grid-cols-2 lg:grid-cols-4 rounded-lg border border-white/[0.08] bg-[#161618] divide-y sm:divide-y-0 sm:divide-x divide-white/[0.07]">
        <div class="p-4 space-y-1">
          <div class="flex items-center gap-2 text-xs text-[#8E8E98]">
            <span class="h-2 w-2 rounded-full bg-[#F43F5E]"></span>
            <span>幽灵主张</span>
          </div>
          <div class="text-2xl font-semibold font-mono tabular-nums text-[#ECECEF]">
            {{ props.scanResult.risk_summary.ghost_claim }}
          </div>
          <div class="text-[11px] text-[#63636C]">缺源码或缺乏压测的量化宣称</div>
        </div>

        <div class="p-4 space-y-1">
          <div class="flex items-center gap-2 text-xs text-[#8E8E98]">
            <span class="h-2 w-2 rounded-full bg-[#EAB308]"></span>
            <span>纸面防御</span>
          </div>
          <div class="text-2xl font-semibold font-mono tabular-nums text-[#ECECEF]">
            {{ props.scanResult.risk_summary.paper_armor }}
          </div>
          <div class="text-[11px] text-[#63636C]">存在吞异常 / 黑名单过滤等高危边界</div>
        </div>

        <div class="p-4 space-y-1">
          <div class="flex items-center gap-2 text-xs text-[#8E8E98]">
            <span class="h-2 w-2 rounded-full bg-[#9D8DF8]"></span>
            <span>AST 反事实探针</span>
          </div>
          <div class="text-2xl font-semibold font-mono tabular-nums text-[#ECECEF]">
            {{ props.scanResult.counterfactual_probes.length }}
          </div>
          <div class="text-[11px] text-[#63636C]">语法合法变异 · 可直接进入面试</div>
        </div>

        <div class="p-4 space-y-1">
          <div class="flex items-center gap-2 text-xs text-[#8E8E98]">
            <span class="h-2 w-2 rounded-full bg-[#34D399]"></span>
            <span>实现已锚定</span>
          </div>
          <div class="text-2xl font-semibold font-mono tabular-nums text-[#ECECEF]">
            {{ props.scanResult.risk_summary.verified_implementation }}
          </div>
          <div class="text-[11px] font-mono text-[#63636C]">commit {{ props.scanResult.commit.slice(0, 8) }}</div>
        </div>
      </div>

      <!-- Quiet Action Toolbar -->
      <div class="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-white/[0.08] bg-[#141416] px-4 py-2.5">
        <div class="text-xs text-[#9A9AA3]">
          <span class="font-mono text-[#ECECEF]">{{ props.scanResult.repository }}</span>
          <span class="mx-2 text-[#52525B]">·</span>
          <span>{{ props.scanResult.evidence_graph.nodes.length }} 图谱节点</span>
          <span class="mx-2 text-[#52525B]">·</span>
          <span>{{ props.scanResult.counterfactual_probes.length }} 反事实 Diff 探针</span>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <button
            @click="emit('open-probe', 0)"
            class="inline-flex items-center gap-1.5 rounded-md bg-[#ECECEF] px-3 py-1.5 text-xs font-medium text-[#0E0E10] hover:bg-white transition cursor-pointer"
          >
            <span>进入反事实面试</span>
            <ArrowRight class="h-3.5 w-3.5" />
          </button>
          <button
            @click="emit('navigate', 'graph')"
            class="inline-flex items-center gap-1.5 rounded-md border border-white/[0.09] bg-[#1B1B1F] px-3 py-1.5 text-xs text-[#D4D4D8] hover:border-white/[0.18] hover:text-white transition cursor-pointer"
          >
            <Network class="h-3.5 w-3.5 text-[#9D8DF8]" />
            <span>证据图谱</span>
          </button>
          <button
            @click="emit('navigate', 'labs')"
            class="inline-flex items-center gap-1.5 rounded-md border border-white/[0.09] bg-[#1B1B1F] px-3 py-1.5 text-xs text-[#D4D4D8] hover:border-white/[0.18] hover:text-white transition cursor-pointer"
          >
            <FlaskConical class="h-3.5 w-3.5 text-[#34D399]" />
            <span>Mini-Agent 沙盒</span>
          </button>
        </div>
      </div>

      <!-- Structured Claim Audit List (Linear Issue List Feel) -->
      <div class="space-y-3">
        <div
          v-for="(audit, idx) in props.scanResult.audits"
          :key="idx"
          class="rounded-lg border border-white/[0.08] bg-[#161618] p-4 lg:p-5 space-y-3 hover:border-white/[0.13] transition-colors"
        >
          <div class="flex flex-wrap items-start justify-between gap-3">
            <div class="space-y-1">
              <div class="flex flex-wrap items-center gap-2">
                <span class="inline-flex items-center gap-1.5 rounded border border-white/[0.08] bg-[#1C1C20] px-2 py-0.5 text-[11px] font-medium" :class="riskMeta[audit.risk_type]?.text || 'text-[#A1A1AA]'">
                  <span class="h-1.5 w-1.5 rounded-full" :class="riskMeta[audit.risk_type]?.dot || 'bg-[#71717A]'"></span>
                  {{ riskMeta[audit.risk_type]?.label || audit.risk_type }}
                </span>
                <span class="text-[14px] font-medium text-[#ECECEF]">{{ audit.headline }}</span>
              </div>
              <p class="text-xs text-[#71717A]">原主张：{{ audit.claim }}</p>
            </div>
            <div v-if="audit.expanded_terms.length" class="flex flex-wrap gap-1">
              <span
                v-for="term in audit.expanded_terms.slice(0, 5)"
                :key="term"
                class="rounded border border-white/[0.06] bg-[#111113] px-1.5 py-0.5 text-[10px] font-mono text-[#71717A]"
              >
                {{ term }}
              </span>
            </div>
          </div>

          <ul class="space-y-1 text-[13px] text-[#A1A1AA]">
            <li v-for="(f, fi) in audit.findings" :key="fi" class="flex items-start gap-2">
              <span class="mt-2 h-1 w-1 shrink-0 rounded-full bg-[#52525B]"></span>
              <span class="leading-relaxed">{{ f }}</span>
            </li>
          </ul>

          <div v-if="audit.evidence.length" class="rounded-md border border-white/[0.07] bg-[#0B0B0D] overflow-hidden">
            <div class="flex items-center justify-between border-b border-white/[0.06] bg-[#121214] px-3 py-1.5 text-[11px] font-mono">
              <span class="text-[#D4D4D8]">
                {{ audit.evidence[0].path }} <span class="text-[#52525B]">::</span>
                <span class="text-[#9D8DF8]">{{ audit.evidence[0].symbol }}</span>
                <span class="ml-1.5 text-[#63636C]">L{{ audit.evidence[0].line_start }}-{{ audit.evidence[0].line_end }}</span>
              </span>
              <span class="text-[#63636C]">CC {{ audit.evidence[0].complexity ?? 1 }}</span>
            </div>
            <pre class="overflow-x-auto p-3 text-xs leading-relaxed text-[#C4C4CC]"><code>{{ audit.evidence[0].excerpt }}</code></pre>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>
