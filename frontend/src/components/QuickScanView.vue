<script setup lang="ts">
import PracticeRibbon from './PracticeRibbon.vue'
import { ref, computed, onMounted, nextTick } from 'vue'
import {
  GitBranch, FileCode2, FileCheck2, MessagesSquare,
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
const dragging = ref(false)
function dropSource(event: DragEvent) {
  dragging.value = false
  if (loading.value || uploading.value) return
  const files = event.dataTransfer?.files
  if (!files?.length) return
  if (files.length !== 1) { errorMsg.value = '请每次选择一份 Python 文件'; return }
  sourceFile.value = files[0]
  errorMsg.value = ''
}
const loading = ref(false)
const uploading = ref(false)
const uploadedFileName = ref('')
const errorMsg = ref('')
const activeFilter = ref<string>('all')
const resultHeader = ref<HTMLElement | null>(null)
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
  if (!input.files?.length) return
  sourceFile.value = input.files[0]
  input.value = ''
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
    await nextTick()
    resultHeader.value?.scrollIntoView({ block: 'nearest' })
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
  <div class="preflight" :class="{ scanned: !!scanResult }">
    <header class="intro">
      <div class="intro-ribbon" aria-hidden="true"><PracticeRibbon/></div>
      <h1>准备面试材料</h1>
      <p>选一份项目源码，写下你做过的工作。面试官会依据代码和你的描述准备追问。</p>
      <button v-if="!props.scanResult" class="text-sm text-brand inline-flex items-center gap-1 mt-3" @click="emit('navigate', 'counterfactual')">没有源码？直接进行岗位面试<ArrowRight :size="15"/></button>
    </header>
    <section class="sheet prep">
      <fieldset :disabled="loading || uploading" class="min-w-0">
          <div class="source-tabs" role="group" aria-label="材料来源">
            <button
              v-for="demo in demos"
              :key="demo.id"
              @click="applyDemo(demo)"
              :aria-pressed="selectedDemo === demo.id"
            >
              <GitBranch class="h-3 w-3 text-muted" />
              <span>{{ demo.id === 'demo-agent-platform' ? '样例一 · 订单智能体' : '样例二 · HTTP 内核' }}</span>
            </button>
            <button
              @click="selectSource(false)"
              :aria-pressed="selectedDemo === null && !fileMode"
            >
              <Code2 class="h-3 w-3 text-muted" />
              <span>自定义公开仓库</span>
            </button>
            <button
              @click="selectSource(true)"
              :aria-pressed="fileMode"
            >
              <FileCode2 /> 我的源码文件
            </button>
          </div>

        <div class="material-grid">
          <div class="claims">
            <div class="field-heading">
              <label for="claim-text">项目经历与技术主张</label>
              <label
                class="import-link"
              >
                <Loader2 v-if="uploading" class="h-3 w-3 animate-spin text-brand" />
                <Upload v-else class="h-3 w-3 text-subtle" />
                <span>{{ uploading ? '解析中...' : '导入简历' }}</span>
                <input type="file" accept=".pdf,.docx,.md,.txt,.log" class="sr-only" @change="handleFileUpload" />
              </label>
            </div>

            <div v-if="uploadedFileName" class="inline-flex items-center gap-1.5 text-xs text-success">
              <FileText class="h-3 w-3" />
              <span>已导入简历：{{ uploadedFileName }}</span>
            </div>

            <textarea
              id="claim-text" v-model="resumeText"
              rows="6"
              placeholder="- 基于 FastAPI + PostgreSQL 实现幂等任务提交，并发下防止重复副作用..."
              class="w-full rounded-md border border-line bg-well px-3 py-2 text-sm leading-relaxed text-ink placeholder-muted focus:border-brand/65 focus:outline-none"
            />
            <p>每行一条，可导入 PDF、DOCX 或 Markdown 简历。</p>
          </div>
          <div v-if="fileMode" class="repository">
            <div class="field-heading"><label for="project-source-file">项目源码</label><span>Python · UTF-8 · 64 KiB 以内</span></div>
            <label class="file-drop" :class="{ dragging }"
              @dragover.prevent="dragging = true" @dragleave="dragging = false" @drop.prevent="dropSource">
              <input id="project-source-file" type="file" accept=".py" class="sr-only" @change="selectFile" />
              <FileCode2 :size="26"/>
              <strong>{{ sourceFile?.name || '点击选择或拖入 .py 文件' }}</strong>
              <span>{{ sourceFile ? '点击更换文件' : '一次核对一份源码' }}</span>
            </label>
            <p>可为同一个独立函数添加1至4条断言，如 <code>assert retry(429) == "later"</code>。支持整数、字符串、布尔值和 None。</p>
          </div>
          <div v-else class="repository">
            <div class="field-heading">
              <label :for="selectedDemo ? undefined : 'repo-url'">项目仓库</label>
              <span v-if="selectedDemo" class="snapshot">内置离线快照</span>
              <span v-else>可选填</span>
            </div>
            <div v-if="selectedDemo" class="repo-input preview-url" :title="repoUrl">
              <GitBranch :size="17"/><code>{{ repoUrl.replace(/^https?:\/\//, '') }}</code>
            </div>
            <div v-else class="repo-input">
              <GitBranch :size="17"/>
              <input id="repo-url" v-model="repoUrl" :disabled="!!selectedDemo" placeholder="https://github.com/owner/repo" />
            </div>
            <p v-if="selectedDemo">已填入示例项目描述，你可以直接开始，或按实际经历修改。</p>
            <p v-else>支持 GitHub 或 AtomGit 公开仓库。若仅提交简历，本次只梳理技术主张。</p>
            <p class="example-tip"><Code2 :size="17"/>想核对具体函数？切换到“我的源码文件”，添加一条输入和预期结果。</p>
          </div>
        </div>
        <div class="scan-submit">
          <span v-if="errorMsg" role="alert" class="text-warning">{{ errorMsg }}</span>
          <span v-else-if="fileMode">源码由当前实例解析并保存摘录。面试时，模型服务可能收到代码片段。</span>
          <span v-else class="flex items-center gap-2"><FileCheck2 :size="15"/>体检结果随任务保存</span>
          <button @click="runScan" :disabled="loading" class="btn-primary">
            <Loader2 v-if="loading" class="size-4 animate-spin" /><Search v-else :size="16" />
            {{ loading ? '扫描分析中...' : '开始穿透体检' }}
          </button>
        </div>
      </fieldset>
    </section>


    <template v-if="props.scanResult">
      <div ref="resultHeader" class="result-header">
        <div class="max-w-[1160px] mx-auto min-h-11 py-1.5 flex flex-wrap items-center justify-between gap-2">
          <div class="flex flex-wrap items-center gap-1 text-sm">
            <button
              @click="activeFilter = 'all'"
              class="rounded px-2 py-1 transition cursor-pointer"
              :class="activeFilter === 'all' ? 'bg-mint text-ink font-medium' : 'text-subtle hover:text-ink'"
            >
              全部主张 <span class="font-mono text-xs tabular-nums text-muted ml-0.5">{{ props.scanResult.audits.length }}</span>
            </button>
            <button
              @click="activeFilter = 'ghost_claim'"
              class="inline-flex items-center gap-1.5 rounded px-2 py-1 transition cursor-pointer"
              :class="activeFilter === 'ghost_claim' ? 'bg-mint text-ink font-medium' : 'text-subtle hover:text-ink'"
            >
              <span class="h-1.5 w-1.5 rounded-full bg-warning"></span>
              指标待佐证 <span class="font-mono text-xs tabular-nums text-muted">{{ props.scanResult.risk_summary.ghost_claim }}</span>
            </button>
            <button
              @click="activeFilter = 'paper_armor'"
              class="inline-flex items-center gap-1.5 rounded px-2 py-1 transition cursor-pointer"
              :class="activeFilter === 'paper_armor' ? 'bg-mint text-ink font-medium' : 'text-subtle hover:text-ink'"
            >
              <span class="h-1.5 w-1.5 rounded-full bg-amberink"></span>
              纸面防御 <span class="font-mono text-xs tabular-nums text-muted">{{ props.scanResult.risk_summary.paper_armor }}</span>
            </button>
            <button
              @click="activeFilter = 'source_candidate'"
              class="inline-flex items-center gap-1.5 rounded px-2 py-1 transition cursor-pointer"
              :class="activeFilter === 'source_candidate' ? 'bg-mint text-ink font-medium' : 'text-subtle hover:text-ink'"
            >
              <span class="h-1.5 w-1.5 rounded-full bg-subtle"></span>
              候选源码 <span class="font-mono text-xs tabular-nums text-muted">{{ props.scanResult.risk_summary.source_candidate }}</span>
            </button>
            <span class="mx-2 text-line">|</span>
            <span class="text-sm text-muted tabular-nums">
              已生成 {{ props.scanResult.counterfactual_probes.length }} 道反事实追问
              <template v-if="props.scanResult.source_file_sha256"> · 文件 SHA-256 <span class="font-mono">{{ props.scanResult.source_file_sha256.slice(0, 12) }}</span></template>
              <template v-else-if="props.scanResult.commit"> · 提交 <span class="font-mono">{{ props.scanResult.commit.slice(0, 7) }}</span></template>
            </span>
          </div>

          <div class="flex flex-wrap items-center gap-2">
            <button
              @click="emit('navigate', 'graph')"
              class="inline-flex items-center gap-1.5 rounded-md btn-secondary px-2.5 py-1 text-sm cursor-pointer"
            >
              <Network class="h-3 w-3 text-brand" />
              <span>证据图谱</span>
            </button>
            <button
              @click="emit('navigate', 'labs')"
              class="inline-flex items-center gap-1.5 rounded-md btn-secondary px-2.5 py-1 text-sm cursor-pointer"
            >
              <FlaskConical class="h-3 w-3 text-success" />
              <span>沙盒实验</span>
            </button>
            <button
              v-if="props.scanResult.counterfactual_probes.length"
              @click="emit('open-probe', 0)" class="btn-secondary text-sm">
              <span>进入反事实追问</span>
            </button>
            <button @click="emit('navigate','counterfactual')" class="btn-primary text-sm">
              <span>进入模拟面试</span>
              <ArrowRight class="h-3 w-3" />
            </button>
          </div>
        </div>
      </div>

      <!-- Linear Hairline List View -->
      <div class="sheet px-4 md:px-6 py-2">
        <div class="max-w-[1160px] mx-auto divide-y divide-line">
          <div v-for="{ audit, idx } in filteredAudits" :key="idx" class="py-3.5">
            <!-- Clickable Compact Row Header -->
            <button
              @click="toggleRow(idx)"
              class="w-full text-left flex items-start justify-between gap-4 group cursor-pointer"
            >
              <div class="flex-1 flex items-start gap-2.5 min-w-0">
                <component
                  :is="expandedRows[idx] ? ChevronDown : ChevronRight"
                  class="h-4 w-4 mt-0.5 shrink-0 text-muted group-hover:text-ink transition-colors"
                />
                <span
                  class="mt-1.5 h-2 w-2 shrink-0 rounded-full"
                  :style="{ backgroundColor: riskLabel(audit.risk_type).dot }"
                />
                <div class="flex-1 min-w-0 space-y-0.5">
                  <div class="flex flex-wrap items-center gap-2">
                    <span class="shrink-0 text-sm font-medium" :style="{ color: riskLabel(audit.risk_type).text }">
                      {{ riskLabel(audit.risk_type).label }}
                    </span>
                    <span class="text-base font-medium text-ink break-words">{{ audit.example_check ? '静态预检 · ' + audit.example_check.summary : audit.headline }}</span>
                  </div>
                  <p class="text-sm text-muted truncate">原主张：{{ audit.claim }}</p>
                </div>
              </div>

              <div class="hidden md:flex items-center gap-2 shrink-0 pt-0.5 text-xs font-mono text-muted whitespace-nowrap">
                <span v-if="audit.evidence.length" class="text-subtle">
                  {{ audit.evidence[0].path }}<template v-if="props.scanResult.evidence_origin !== 'legacy'">:{{ audit.evidence[0].line_start }}-{{ audit.evidence[0].line_end }}</template>
                </span>
                <span v-if="audit.evidence.length" class="text-muted">
                  圈复杂度 {{ audit.evidence[0].complexity ?? 1 }}
                </span>
              </div>
            </button>

            <!-- Expanded Detail Drawer -->
            <div v-if="expandedRows[idx]" class="mt-3 pl-9 space-y-3">
              <p v-if="audit.example_check?.path" class="text-xs font-mono text-body">{{ audit.example_check.path }} · L{{ audit.example_check.line }}</p>
              <ul class="space-y-1 text-sm leading-relaxed text-subtle">
                <li v-for="(f, fi) in audit.findings" :key="fi" class="flex items-start gap-2">
                  <span class="mt-2 h-1 w-1 shrink-0 rounded-full bg-muted" />
                  <span>{{ f }}</span>
                </li>
              </ul>

              <div v-if="audit.expanded_terms.length" class="flex flex-wrap items-center gap-1.5 text-xs">
                <span class="text-muted">双语检索映射：</span>
                <span
                  v-for="term in audit.expanded_terms.slice(0, 8)"
                  :key="term"
                  class="rounded border border-line bg-paper px-1.5 py-0.2 font-mono text-xs text-subtle"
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

    <ol v-else class="workflow">
      <li><FileCheck2/><div><strong>核对源码</strong><p>找到每条主张对应的代码位置</p></div></li>
      <li><MessagesSquare/><div><strong>进入面试</strong><p>定制环节，选择文字、语音或视频</p></div></li>
      <li><Network/><div><strong>回看证据</strong><p>对照原话、提交和实际运行结果</p></div></li>
    </ol>
  </div>
</template>

<style scoped>
.preflight{max-width:1180px;margin:auto;padding:30px clamp(20px,3vw,48px) 48px;font-size:14px}
.intro{padding:26px 30px;position:relative;isolation:isolate;overflow:hidden;border-radius:var(--lz-panel) var(--lz-panel) 0 0;background:linear-gradient(130deg,#eaf2ff,#f5f8ff 60%,#fbecf2)}
.intro-ribbon{position:absolute;pointer-events:none;z-index:-1;right:-6%;width:48%;top:-25%}
.intro h1{font-size:25px;font-weight:650;color:var(--lz-ink);letter-spacing:.02em}
.intro p{max-width:62%;color:var(--lz-sub);line-height:1.75;margin-top:6px}
.prep{--pad:clamp(20px,2.3vw,32px);border-top:0;border-radius:0 0 var(--lz-panel) var(--lz-panel)}
.source-tabs{display:flex;align-items:stretch;overflow-x:auto;border-bottom:1px solid var(--color-line);padding:0 var(--pad);gap:clamp(14px,2.2vw,32px);scrollbar-width:thin}
.source-tabs button{display:flex;align-items:center;gap:7px;color:var(--color-subtle);font-weight:500;white-space:nowrap;padding-block:18px;border-bottom:2px solid transparent}
.source-tabs svg{width:16px;height:16px;color:inherit}
.source-tabs button[aria-pressed=true],.source-tabs button:hover{color:var(--color-brand);border-bottom-color:var(--color-brand);font-weight:600}
.material-grid{display:grid;grid-template-columns:1.36fr 1fr;gap:var(--pad);padding:24px var(--pad)}
.material-grid>div{min-width:0}
.material-grid p{font-size:13px;color:var(--color-subtle);line-height:1.8;margin-top:10px;overflow-wrap:anywhere}
.field-heading,.scan-submit{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
.field-heading{margin-bottom:12px;min-height:25px}
.field-heading label:first-child{font-size:15px;font-weight:600}
.field-heading span{font-size:12px;color:var(--color-subtle)}
.field-heading .snapshot{background:var(--color-mint);padding:3px 8px;color:var(--color-brand);border-radius:6px}
.import-link,.file-drop{color:var(--color-brand);cursor:pointer;display:flex;align-items:center;gap:6px;position:relative}
.import-link svg{height:15px;width:15px;color:inherit}
.field-heading .import-link span{color:inherit;font-size:13px}
.claims textarea,.repo-input,.file-drop{display:flex;border:1px solid var(--color-edge);border-radius:10px;background:var(--lz-tint)}
.claims textarea{font-size:14px;padding:14px 16px;line-height:1.88;min-height:144px;resize:vertical}
.repo-input{padding-inline:12px;align-items:center;gap:9px;color:var(--color-subtle)}
.repo-input input{width:100%;min-width:0;line-height:46px;outline:none;font:14px/46px var(--font-mono)}
.preview-url{min-height:48px;padding-block:8px;overflow-wrap:anywhere;font-size:13px}
.file-drop{border:1px dashed #a7bcec;flex-direction:column;justify-content:center;min-height:120px;font-size:14px;padding:16px;text-align:center;overflow-wrap:anywhere}
.file-drop strong{max-width:100%}.file-drop span{color:var(--color-muted);font-size:12px}
.file-drop.dragging,.file-drop:hover{background:var(--color-mint)}
.file-drop:focus-within,.import-link:focus-within,.repo-input:focus-within,.claims textarea:focus{outline:none;border-color:var(--color-brand);box-shadow:0 0 0 3px #305bd818}
.repository .example-tip{display:flex;gap:9px;margin-top:22px;padding:13px 14px;border-radius:9px;background:var(--lz-sky);color:var(--lz-sub)}
.example-tip svg{margin-top:3px;color:var(--color-brand)}
.scan-submit{padding:16px var(--pad);border-top:1px solid var(--color-line);font-size:13px;color:var(--color-muted)}
.scan-submit .btn-primary{min-height:42px;padding:8px 22px;font-size:15px;margin-left:auto}
.workflow{display:grid;grid-template-columns:repeat(3,1fr);padding:30px 6px;gap:20px}
.workflow li{display:flex;gap:12px;font-size:14px;color:var(--color-body)}
.workflow svg{color:var(--color-brand);width:21px}
.workflow p{font-size:13px;color:var(--color-muted);margin-top:5px}
.result-header{margin-block:20px 12px}.result-header>div>div{flex-wrap:wrap}
.scanned .intro{background-size:auto,42% auto,auto;padding-block:19px}
@media(max-width:980px){
 .preflight{padding:18px}.intro p{max-width:68%}
 .material-grid{grid-template-columns:1fr}
 .workflow{grid-template-columns:1fr}.claims textarea{font-size:14px}
}
@media(max-width:640px){
 .intro{padding:20px 16px;background:var(--lz-sky)}.intro-ribbon{display:none}.intro p{max-width:none}.intro h1{font-size:22px}
 .prep{--pad:16px}.preflight{padding:14px 12px}
 .source-tabs{display:grid;grid-template-columns:1fr 1fr;gap:0 6px;font-size:13px}
 .source-tabs button{padding-block:11px;gap:4px}.material-grid{padding-block:18px}
 .scan-submit .btn-primary{width:100%}.result-header button{font-size:12px;padding:6px 8px}
}
</style>
