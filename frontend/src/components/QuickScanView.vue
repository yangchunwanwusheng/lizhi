<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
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
  ChevronDown,
  ChevronRight,
} from 'lucide-vue-next'
import { api, type DemoPreset, type QuickScanResult } from '../api'
import { riskLabel } from '../i18n'
import CodeViewer from './CodeViewer.vue'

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
const fileMode = ref(false)
const sourceFile = ref<File | null>(null)
const loading = ref(false)
const uploading = ref(false)
const uploadedFileName = ref('')
const errorMsg = ref('')
const activeFilter = ref<string>('all')
const expandedRows = ref<Record<number, boolean>>({ 0: true })

onMounted(async () => {
  try {
    demos.value = await api.listDemos()
    if (demos.value.length > 0 && selectedDemo.value !== null && !resumeText.value) {
      applyDemo(demos.value[0])
    }
  } catch (err: any) {
    errorMsg.value = err?.message || '无法加载内置示例'
  }
})

function applyDemo(demo: DemoPreset) {
  fileMode.value = false
  sourceFile.value = null
  errorMsg.value = ''
  selectedDemo.value = demo.id
  resumeText.value = demo.default_resume
  repoUrl.value = demo.repo_url
  uploadedFileName.value = ''
}

function selectSource(useFile: boolean) {
  if (selectedDemo.value === null && fileMode.value === useFile) return
  const preset = demos.value.find(demo => demo.id === selectedDemo.value)
  if (preset && resumeText.value === preset.default_resume) resumeText.value = ''
  selectedDemo.value = null
  fileMode.value = useFile
  sourceFile.value = null
  errorMsg.value = ''
  repoUrl.value = ''
}

function selectFile(event: Event) {
  const input = event.target as HTMLInputElement
  sourceFile.value = input.files?.[0] ?? null
  errorMsg.value = ''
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
    uploadedFileName.value = `${parsed.filename}（${parsed.char_count} 字）`
  } catch (err: any) {
    errorMsg.value = err?.message || '简历解析失败，请确认文件未加密且不超过 5 MB'
  } finally {
    uploading.value = false
    input.value = ''
  }
}

async function runScan() {
  if (!resumeText.value.trim()) {
    errorMsg.value = '请先粘贴项目经历、导入 PDF/DOCX 简历或选择一个内置样例'
    return
  }
  loading.value = true
  errorMsg.value = ''
  try {
    const payload: Parameters<typeof api.quickScan>[0] = {
      resume_text: resumeText.value,
      repo_url: selectedDemo.value || fileMode.value ? '' : repoUrl.value.trim(),
      demo_preset: selectedDemo.value,
      mission_id: props.missionId || null,
    }
    if (fileMode.value) {
      const file = sourceFile.value
      if (!file || !file.name.endsWith('.py') || !file.size || file.size > 65536) {
        throw new Error('请选择一份不超过64 KiB的非空 .py 文件')
      }
      const bytes = await file.arrayBuffer()
      let text: string
      try {
        text = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes)
      } catch {
        throw new Error('请将源码保存为UTF-8后再选择文件')
      }
      payload.source_file = { name: file.name, text }
    }
    const res = await api.quickScan(payload)
    expandedRows.value = { 0: true }
    activeFilter.value = 'all'
    emit('scanned', res)
  } catch (err: any) {
    errorMsg.value = err?.message || '体检失败，请检查仓库地址是否为公开 GitHub/AtomGit 仓库'
  } finally {
    loading.value = false
  }
}

const filteredAudits = computed(() => {
  const list = props.scanResult?.audits || []
  if (activeFilter.value === 'all') return list.map((a, idx) => ({ audit: a, idx }))
  return list
    .map((a, idx) => ({ audit: a, idx }))
    .filter(({ audit }) => audit.risk_type === activeFilter.value)
})

function toggleRow(idx: number) {
  expandedRows.value[idx] = !expandedRows.value[idx]
}
</script>

<template>
  <div class="min-h-full flex flex-col">
    <!-- Top Compact Workspace Input Area (No Nested Cards) -->
    <section class="border-b border-white/[0.075] bg-[#141417]/60 px-5 py-5 lg:px-8">
      <fieldset :disabled="loading || uploading" class="min-w-0 max-w-[1160px] mx-auto space-y-4">
        <div class="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 class="text-[16px] font-semibold tracking-tight text-[#EAEAEF]">简历与源码穿透体检</h1>
            <p class="text-[12.5px] text-[#70707C] mt-0.5">
              逐条查看项目主张对应的源码摘录，核对具体样例，并为面试准备追问。
            </p>
          </div>

          <div class="inline-flex flex-wrap items-center gap-1 rounded-md border border-white/[0.075] bg-[#111113] p-0.5">
            <button
              v-for="demo in demos"
              :key="demo.id"
              @click="applyDemo(demo)"
              class="inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-[11.5px] transition cursor-pointer"
              :class="
                selectedDemo === demo.id
                  ? 'bg-[#212126] text-[#EAEAEF] font-medium shadow-[inset_0_1px_0_rgba(255,255,255,0.06)]'
                  : 'text-[#84848F] hover:text-[#EAEAEF]'
              "
            >
              <GitBranch class="h-3 w-3 text-[#62626D]" />
              <span>{{ demo.id === 'demo-agent-platform' ? '样例一 · 订单智能体' : '样例二 · HTTP 内核' }}</span>
            </button>
            <button
              @click="selectSource(false)"
              class="inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-[11.5px] transition cursor-pointer"
              :class="
                selectedDemo === null && !fileMode
                  ? 'bg-[#212126] text-[#EAEAEF] font-medium shadow-[inset_0_1px_0_rgba(255,255,255,0.06)]'
                  : 'text-[#84848F] hover:text-[#EAEAEF]'
              "
            >
              <Code2 class="h-3 w-3 text-[#62626D]" />
              <span>自定义公开仓库</span>
            </button>
            <button
              @click="selectSource(true)"
              class="inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-[11.5px] cursor-pointer"
              :class="fileMode ? 'bg-[#212126] text-[#EAEAEF] font-medium' : 'text-[#84848F] hover:text-[#EAEAEF]'"
            >
              <FileText class="h-3 w-3" /> 我的源码文件
            </button>
          </div>
        </div>

        <div class="grid gap-4 lg:grid-cols-12">
          <div class="lg:col-span-7 space-y-1.5">
            <div class="flex items-center justify-between gap-2">
              <label class="text-[11.5px] font-medium text-[#9898A3]">项目经历与技术主张（支持纯中文描述）</label>
              <label
                class="inline-flex items-center gap-1.5 rounded-md btn-secondary px-2 py-0.5 text-[11px] cursor-pointer"
              >
                <Loader2 v-if="uploading" class="h-3 w-3 animate-spin text-[#8B7CF6]" />
                <Upload v-else class="h-3 w-3 text-[#84848F]" />
                <span>{{ uploading ? '解析中...' : '导入 PDF / DOCX / Markdown' }}</span>
                <input type="file" accept=".pdf,.docx,.md,.txt,.log" class="hidden" @change="handleFileUpload" />
              </label>
            </div>

            <div v-if="uploadedFileName" class="inline-flex items-center gap-1.5 text-[11px] text-[#7DD4AE]">
              <FileText class="h-3 w-3" />
              <span>已导入简历：{{ uploadedFileName }}</span>
            </div>

            <textarea
              v-model="resumeText"
              rows="4"
              placeholder="- 基于 FastAPI + PostgreSQL 实现幂等任务提交，并发下防止重复副作用..."
              class="w-full rounded-md border border-white/[0.08] bg-[#0C0C0E] px-3 py-2 text-[12.5px] leading-relaxed text-[#EAEAEF] placeholder-[#52525C] focus:border-[#8B7CF6]/65 focus:outline-none"
            />
            <p class="text-xs text-[#9898A3]">每行一条主张。核对 Python 函数的具体输入和预期值时，可写 <code>assert add_one(2) == 3</code>。</p>
          </div>

          <div class="lg:col-span-5 flex flex-col justify-between gap-3">
            <div v-if="fileMode" class="space-y-1.5">
              <label for="project-source-file" class="text-xs font-medium text-[#9898A3]">选择 Python 源码文件</label>
              <input id="project-source-file" type="file" accept=".py" class="block w-full text-xs text-[#D4D4DC]" @change="selectFile" />
              <p class="text-xs text-[#9898A3]">限一份UTF-8文件，最大64 KiB。当前实例核对文件并在任务中保存摘录和追问。之后提交面试回答时，已配置的模型服务可能收到代码片段。</p>
            </div>
            <div v-else class="space-y-1.5">
              <div class="flex items-center justify-between text-[11.5px]">
                <label class="font-medium text-[#9898A3]">目标开源仓库地址</label>
                <span v-if="selectedDemo" class="text-[11px] text-[#62626D]">内置离线快照</span>
              </div>
              <input
                v-model="repoUrl"
                :disabled="!!selectedDemo"
                placeholder="https://github.com/owner/repo"
                class="w-full rounded-md border border-white/[0.08] bg-[#0C0C0E] px-3 py-2 text-xs font-mono text-[#D4D4DC] placeholder-[#52525C] focus:border-[#8B7CF6]/65 focus:outline-none disabled:opacity-60"
              />
            </div>

            <div class="flex items-center justify-between gap-3">
              <span v-if="errorMsg" class="text-xs text-[#F29CA0]">{{ errorMsg }}</span>
              <span v-else class="text-[11px] text-[#62626D]">体检结果自动保存至本地任务</span>
              <button
                @click="runScan"
                :disabled="loading"
                class="inline-flex shrink-0 items-center gap-1.5 rounded-md btn-primary px-3.5 py-1.5 text-xs font-medium disabled:opacity-50 cursor-pointer"
              >
                <Loader2 v-if="loading" class="h-3.5 w-3.5 animate-spin" />
                <Search v-else class="h-3.5 w-3.5" />
                <span>{{ loading ? '扫描分析中...' : '开始穿透体检' }}</span>
              </button>
            </div>
          </div>
        </div>
      </fieldset>
    </section>

    <!-- Linear Single-Line Filter & Summary Strip + Borderless Issue List -->
    <template v-if="props.scanResult">
      <div class="border-b border-white/[0.075] bg-[#111113] px-5 lg:px-8">
        <div class="max-w-[1160px] mx-auto min-h-11 py-1.5 flex flex-wrap items-center justify-between gap-2">
          <div class="flex flex-wrap items-center gap-1 text-[12px]">
            <button
              @click="activeFilter = 'all'"
              class="rounded px-2 py-1 transition cursor-pointer"
              :class="activeFilter === 'all' ? 'bg-white/[0.08] text-[#EAEAEF] font-medium' : 'text-[#84848F] hover:text-[#EAEAEF]'"
            >
              全部主张 <span class="font-mono text-[11px] tabular-nums text-[#70707C] ml-0.5">{{ props.scanResult.audits.length }}</span>
            </button>
            <button
              @click="activeFilter = 'ghost_claim'"
              class="inline-flex items-center gap-1.5 rounded px-2 py-1 transition cursor-pointer"
              :class="activeFilter === 'ghost_claim' ? 'bg-white/[0.08] text-[#EAEAEF] font-medium' : 'text-[#84848F] hover:text-[#EAEAEF]'"
            >
              <span class="h-1.5 w-1.5 rounded-full bg-[#E56B6F]"></span>
              指标待佐证 <span class="font-mono text-[11px] tabular-nums text-[#70707C]">{{ props.scanResult.risk_summary.ghost_claim }}</span>
            </button>
            <button
              @click="activeFilter = 'paper_armor'"
              class="inline-flex items-center gap-1.5 rounded px-2 py-1 transition cursor-pointer"
              :class="activeFilter === 'paper_armor' ? 'bg-white/[0.08] text-[#EAEAEF] font-medium' : 'text-[#84848F] hover:text-[#EAEAEF]'"
            >
              <span class="h-1.5 w-1.5 rounded-full bg-[#D9A74A]"></span>
              纸面防御 <span class="font-mono text-[11px] tabular-nums text-[#70707C]">{{ props.scanResult.risk_summary.paper_armor }}</span>
            </button>
            <button
              @click="activeFilter = 'source_candidate'"
              class="inline-flex items-center gap-1.5 rounded px-2 py-1 transition cursor-pointer"
              :class="activeFilter === 'source_candidate' ? 'bg-white/[0.08] text-[#EAEAEF] font-medium' : 'text-[#84848F] hover:text-[#EAEAEF]'"
            >
              <span class="h-1.5 w-1.5 rounded-full bg-[#9898A3]"></span>
              候选源码 <span class="font-mono text-[11px] tabular-nums text-[#70707C]">{{ props.scanResult.risk_summary.source_candidate }}</span>
            </button>
            <span class="mx-2 text-[#32323A]">|</span>
            <span class="text-[11.5px] text-[#70707C] tabular-nums">
              已生成 {{ props.scanResult.counterfactual_probes.length }} 道反事实追问
              <template v-if="props.scanResult.source_file_sha256"> · 文件 SHA-256 <span class="font-mono">{{ props.scanResult.source_file_sha256.slice(0, 12) }}</span></template>
              <template v-else-if="props.scanResult.commit"> · 提交 <span class="font-mono">{{ props.scanResult.commit.slice(0, 7) }}</span></template>
            </span>
          </div>

          <div class="flex items-center gap-2 shrink-0">
            <button
              @click="emit('navigate', 'graph')"
              class="inline-flex items-center gap-1.5 rounded-md btn-secondary px-2.5 py-1 text-[11.5px] cursor-pointer"
            >
              <Network class="h-3 w-3 text-[#8B7CF6]" />
              <span>证据图谱</span>
            </button>
            <button
              @click="emit('navigate', 'labs')"
              class="inline-flex items-center gap-1.5 rounded-md btn-secondary px-2.5 py-1 text-[11.5px] cursor-pointer"
            >
              <FlaskConical class="h-3 w-3 text-[#4FBC8D]" />
              <span>沙盒实验</span>
            </button>
            <button
              @click="emit('open-probe', 0)"
              class="inline-flex items-center gap-1 rounded-md btn-primary px-2.5 py-1 text-[11.5px] font-medium cursor-pointer"
            >
              <span>进入反事实追问</span>
              <ArrowRight class="h-3 w-3" />
            </button>
          </div>
        </div>
      </div>

      <!-- Linear Hairline List View -->
      <div class="flex-1 px-5 lg:px-8 py-2">
        <div class="max-w-[1160px] mx-auto divide-y divide-white/[0.065]">
          <div v-for="{ audit, idx } in filteredAudits" :key="idx" class="py-3.5">
            <!-- Clickable Compact Row Header -->
            <button
              @click="toggleRow(idx)"
              class="w-full text-left flex items-start justify-between gap-4 group cursor-pointer"
            >
              <div class="flex-1 flex items-start gap-2.5 min-w-0">
                <component
                  :is="expandedRows[idx] ? ChevronDown : ChevronRight"
                  class="h-4 w-4 mt-0.5 shrink-0 text-[#62626D] group-hover:text-[#EAEAEF] transition-colors"
                />
                <span
                  class="mt-1.5 h-2 w-2 shrink-0 rounded-full"
                  :style="{ backgroundColor: riskLabel(audit.risk_type).dot }"
                />
                <div class="flex-1 min-w-0 space-y-0.5">
                  <div class="flex flex-wrap items-center gap-2">
                    <span class="shrink-0 text-[11.5px] font-medium" :style="{ color: riskLabel(audit.risk_type).text }">
                      {{ riskLabel(audit.risk_type).label }}
                    </span>
                    <span class="text-[13.5px] font-medium text-[#EAEAEF] break-words">{{ audit.example_check?.summary ?? audit.headline }}</span>
                  </div>
                  <p class="text-[12px] text-[#70707C] truncate">原主张：{{ audit.claim }}</p>
                </div>
              </div>

              <div class="hidden md:flex items-center gap-2 shrink-0 pt-0.5 text-[11px] font-mono text-[#70707C] whitespace-nowrap">
                <span v-if="audit.evidence.length" class="text-[#9898A3]">
                  {{ audit.evidence[0].path }}<template v-if="props.scanResult.evidence_origin !== 'legacy'">:{{ audit.evidence[0].line_start }}-{{ audit.evidence[0].line_end }}</template>
                </span>
                <span v-if="audit.evidence.length" class="text-[#52525C]">
                  圈复杂度 {{ audit.evidence[0].complexity ?? 1 }}
                </span>
              </div>
            </button>

            <!-- Expanded Detail Drawer -->
            <div v-if="expandedRows[idx]" class="mt-3 pl-9 space-y-3">
              <p v-if="audit.example_check?.path" class="text-xs font-mono text-[#C4C4CE]">{{ audit.example_check.path }} · L{{ audit.example_check.line }}</p>
              <ul class="space-y-1 text-[12.5px] leading-relaxed text-[#A4A4AF]">
                <li v-for="(f, fi) in audit.findings" :key="fi" class="flex items-start gap-2">
                  <span class="mt-2 h-1 w-1 shrink-0 rounded-full bg-[#52525C]" />
                  <span>{{ f }}</span>
                </li>
              </ul>

              <div v-if="audit.expanded_terms.length" class="flex flex-wrap items-center gap-1.5 text-[11px]">
                <span class="text-[#62626D]">双语检索映射：</span>
                <span
                  v-for="term in audit.expanded_terms.slice(0, 8)"
                  :key="term"
                  class="rounded border border-white/[0.06] bg-[#141417] px-1.5 py-0.2 font-mono text-[10.5px] text-[#84848F]"
                >
                  {{ term }}
                </span>
              </div>

              <CodeViewer
                v-if="audit.evidence.length"
                :code="audit.evidence[0].excerpt"
                :start-line="props.scanResult.evidence_origin === 'legacy' ? 1 : audit.evidence[0].line_start"
                :title="`${audit.evidence[0].path} · ${audit.evidence[0].symbol}`"
                :subtitle="props.scanResult.evidence_origin === 'legacy' ? '摘录内行号，原文件位置待核对' : `第 ${audit.evidence[0].line_start}-${audit.evidence[0].line_end} 行 · 圈复杂度 ${audit.evidence[0].complexity ?? 1}`"
                max-height="260px"
              />
            </div>
          </div>
        </div>
      </div>
    </template>

    <!-- Quiet Empty State -->
    <div v-else class="flex-1 flex items-center justify-center p-10 text-center">
      <div class="space-y-2 max-w-sm">
        <p class="text-[13px] text-[#9898A3]">选择源码文件、公开仓库或内置样例，点击「开始穿透体检」。</p>
        <p class="text-xs text-[#62626D]">体检完成后将自动构建证据链图谱与反事实代码追问。</p>
      </div>
    </div>
  </div>
</template>
