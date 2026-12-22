<script setup lang="ts">
import { ref, computed, watch, onMounted } from 'vue'
import {
  GitCommit,
  Scale,
  Send,
  Loader2,
  ShieldCheck,
} from 'lucide-vue-next'
import {
  api,
  type ReferenceCard,
  type EvidenceSpan,
  type QuickScanResult,
  type VerificationResult,
  type WorkflowTraceStep,
} from '../api'
import { verdictLabel } from '../i18n'
import CodeEditor from './CodeEditor.vue'
import CodeViewer from './CodeViewer.vue'

const props = defineProps<{
  missionId: string
  initialCardId?: string
  userEvidence: EvidenceSpan[]
  origin?: QuickScanResult['evidence_origin']
}>()

const emit = defineEmits<{
  (e: 'state-updated', trace?: WorkflowTraceStep[]): void
}>()

const cards = ref<ReferenceCard[]>([])
const activeId = ref('')
const selectedEvidenceIdx = ref(0)
const userSnippet = ref('')
const selectedPromptIdx = ref(0)
const answerText = ref('')
const evaluating = ref(false)
const evalError = ref('')
const evalResult = ref<VerificationResult | null>(null)
const evaluatedAnswer = ref('')

onMounted(async () => {
  const res = await api.listReferenceCards()
  cards.value = res.cards
  activeId.value = props.initialCardId ?? cards.value[0]?.id ?? ''
  syncSnippetFromEvidence()
})

watch(() => props.userEvidence, () => syncSnippetFromEvidence(), { deep: true })

watch(activeId, () => {
  selectedPromptIdx.value = 0
  evalResult.value = null
  evalError.value = ''
})

function syncSnippetFromEvidence() {
  if (props.userEvidence.length > 0) {
    const idx = Math.min(selectedEvidenceIdx.value, props.userEvidence.length - 1)
    selectUserEvidence(idx)
  } else if (!userSnippet.value) {
    userSnippet.value =
      '# 可先运行「简历与源码体检」自动带入仓库片段，或直接粘贴你的实现代码：\n' +
      'def dispatch_task(task, tools):\n' +
      '    return tools[task["name"]](task["args"])'
  }
}

function selectUserEvidence(idx: number) {
  selectedEvidenceIdx.value = idx
  const ev = props.userEvidence[idx]
  if (ev) {
    const location = props.origin === 'repository' || props.origin === 'file' ? `第 ${ev.line_start}-${ev.line_end} 行`
      : props.origin === 'example' ? '内置示例' : '历史摘录，原文件位置待核对'
    userSnippet.value = `# ${ev.path} · ${location} (${ev.symbol})\n${ev.excerpt}`
  }
}

const activeCard = computed(() => cards.value.find((c) => c.id === activeId.value) || null)

const activeQuestion = computed(() => {
  if (!activeCard.value) return ''
  return activeCard.value.comparison_prompts[selectedPromptIdx.value] || activeCard.value.design_question
})

async function submitComparison() {
  if (!activeCard.value || !answerText.value.trim()) return
  evaluating.value = true
  const submittedAnswer = answerText.value
  evalError.value = ''
  try {
    const res = await api.evalReference({
      mission_id: props.missionId || null,
      card_id: activeCard.value.id,
      user_snippet: userSnippet.value,
      question: activeQuestion.value,
      answer: submittedAnswer,
    })
    evaluatedAnswer.value = submittedAnswer
    evalResult.value = res
    emit('state-updated', res.workflow_trace)
  } catch (err: any) {
    evalError.value = err?.message || '对照评估失败'
  } finally {
    evaluating.value = false
  }
}
</script>

<template>
  <div class="flex-1 min-h-0 flex flex-col overflow-hidden">
    <!-- Top Slim Reference Project Switcher -->
    <div class="min-h-10 shrink-0 border-b border-line bg-paper/60 px-4 py-1.5 flex flex-wrap items-center justify-between gap-2">
      <div class="flex flex-wrap items-center gap-1">
        <button
          v-for="c in cards"
          :key="c.id"
          @click="activeId = c.id"
          class="rounded px-2.5 py-1 text-sm transition cursor-pointer"
          :class="
            activeId === c.id
              ? 'bg-soft text-ink font-medium'
              : 'text-subtle hover:text-ink'
          "
        >
          {{ c.project.split('/')[1]?.trim() || c.project }}
        </button>
      </div>
      <div v-if="activeCard" class="flex items-center gap-2 text-xs font-mono text-muted">
        <GitCommit class="h-3 w-3" />
        <span>本地示范 SHA-256 {{ activeCard.commit.slice(0, 10) }} · 第{{ activeCard.line_start }}–{{ activeCard.line_end }}行 · {{ activeCard.license }}</span>
        <a v-if="activeCard.reference_url" :href="activeCard.reference_url" target="_blank" rel="noopener noreferrer">相关阅读</a>
      </div>
    </div>

    <!-- Scrollable Split Comparison + Evaluation Body -->
    <p v-if="props.initialCardId && !activeCard && cards.length" class="p-4 text-sm">推荐的标杆资料已不在当前目录，请重新选择。</p>
    <div v-if="activeCard" class="flex-1 min-h-0 overflow-y-auto divide-y divide-line">
      <!-- Seamless 1px-Divided Side-by-Side Code Panes -->
      <div class="grid md:grid-cols-12 divide-y md:divide-y-0 md:divide-x divide-line min-h-[320px]">
        <!-- Left: User Repo CodeEditor -->
        <div class="md:col-span-6 flex flex-col min-w-0 bg-well">
          <div v-if="userEvidence.length > 0" class="flex flex-wrap items-center gap-1 border-b border-line bg-paper px-3 py-1.5 text-xs">
            <span class="text-muted mr-1">我的代码切片：</span>
            <button
              v-for="(ev, idx) in userEvidence.slice(0, 5)"
              :key="`${ev.path}-${ev.symbol}-${idx}`"
              @click="selectUserEvidence(idx)"
              class="rounded px-1.5 py-0.5 font-mono text-xs transition cursor-pointer"
              :class="
                selectedEvidenceIdx === idx
                  ? 'bg-soft text-ink'
                  : 'text-muted hover:text-body'
              "
            >
              {{ ev.symbol }}
            </button>
          </div>
          <div class="flex-1 min-h-[280px]">
            <CodeEditor
              v-model="userSnippet"
              filename="我的仓库代码"
              language-label="可编辑对照"
              :min-rows="12"
            />
          </div>
        </div>

        <!-- Right: openJiuwen Reference CodeViewer -->
        <div class="md:col-span-6 flex flex-col min-w-0 bg-canvas p-3">
          <CodeViewer
            :code="activeCard.excerpt"
            mode="python"
            :title="`${activeCard.project} · ${activeCard.path}`"
            max-height="320px"
            wrap
          />
        </div>
      </div>

      <!-- Bottom Tradeoff & Dual-Review Section -->
      <div class="px-5 py-5 lg:px-8">
        <div class="max-w-[1160px] mx-auto grid gap-6 lg:grid-cols-12">
          <!-- Left: Architecture Tradeoffs + Prompts -->
          <div class="lg:col-span-5 space-y-4">
            <div class="space-y-2">
              <h3 class="text-[14px] font-semibold text-ink">{{ activeCard.title }}</h3>
              <p class="text-sm leading-relaxed text-subtle">{{ activeCard.design_question }}</p>
            </div>

            <div class="space-y-1.5 pt-2 border-t border-line">
              <div class="flex items-center gap-1.5 text-xs font-medium text-amberink">
                <Scale class="h-3.5 w-3.5" />
                <span>架构权衡与适用边界</span>
              </div>
              <ul class="space-y-1 text-xs leading-relaxed text-subtle">
                <li v-for="(t, i) in activeCard.tradeoffs" :key="i">· {{ t }}</li>
              </ul>
            </div>

            <div class="space-y-1.5 pt-2 border-t border-line">
              <div class="text-xs font-medium text-subtle">点选架构对照问题</div>
              <div class="space-y-1">
                <button
                  v-for="(q, i) in activeCard.comparison_prompts"
                  :key="i"
                  @click="selectedPromptIdx = i; evalResult = null"
                  class="w-full text-left rounded-md px-2.5 py-2 text-xs leading-relaxed transition cursor-pointer border-l-2"
                  :class="
                    selectedPromptIdx === i
                      ? 'border-brand bg-soft text-ink'
                      : 'border-transparent text-subtle hover:bg-soft hover:text-body'
                  "
                >
                  {{ i + 1 }}. {{ q }}
                </button>
              </div>
            </div>
          </div>

          <!-- Right: Interactive Answer + Dual-Review Verdict -->
          <div class="lg:col-span-7 space-y-4">
            <div class="space-y-2.5">
              <div class="text-xs font-medium text-brand">当前架构对照问题</div>
              <p class="text-sm leading-relaxed text-ink">{{ activeQuestion }}</p>
              <textarea
                v-model="answerText"
                rows="4"
                placeholder="对比两种实现，说明你在状态隔离、并发锁、契约边界或成本上的取舍。"
                class="w-full rounded-md border border-line bg-well p-3 text-sm leading-relaxed text-ink placeholder-muted focus:border-brand/65 focus:outline-none"
              />
              <div class="flex flex-wrap items-center justify-between gap-2">
                <span v-if="evalError" class="text-xs text-warning">{{ evalError }}</span>
                <span v-else-if="props.origin !== 'file'" class="text-xs text-muted">提交后记录你的对照回答</span>
                <span v-if="props.origin === 'file'" class="text-xs text-subtle">如已配置模型，提交评估时会向模型服务发送当前片段与回答。</span>
                <button
                  @click="submitComparison"
                  :disabled="evaluating || !answerText.trim()"
                  class="inline-flex items-center gap-1.5 rounded-md btn-primary px-3.5 py-1.5 text-xs font-medium disabled:opacity-50 cursor-pointer"
                >
                  <Loader2 v-if="evaluating" class="h-3.5 w-3.5 animate-spin" />
                  <Send v-else class="h-3.5 w-3.5" />
                  <span>{{ evaluating ? '处理中...' : '提交对照评估' }}</span>
                </button>
              </div>
            </div>

            <!-- Dual-Review Result -->
            <div v-if="evalResult" class="pt-4 border-t border-line space-y-3">
              <div class="flex items-center justify-between gap-2 text-xs">
                <span class="inline-flex items-center gap-1.5 font-medium text-ink">
                  <ShieldCheck class="h-3.5 w-3.5 text-success" />
                  架构对照反馈
                </span>
                <span class="inline-flex items-center gap-1.5 font-medium" :style="{ color: verdictLabel(evalResult.verdict).text }">
                  <span class="h-1.5 w-1.5 rounded-full" :style="{ backgroundColor: verdictLabel(evalResult.verdict).dot }" />
                  {{ verdictLabel(evalResult.verdict).label }}
                </span>
              </div>

              <p v-if="evalResult.verdict === 'ungraded'" class="whitespace-pre-wrap text-sm text-subtle">你的回答：{{ evaluatedAnswer }}</p>
              <p class="text-sm leading-relaxed text-body">{{ evalResult.summary }}</p>

              <div v-if="evalResult.reference_points?.length" class="space-y-1 text-xs"><div class="font-medium text-brand">参考要点（自查）</div><ul class="text-subtle"><li v-for="(point, i) in evalResult.reference_points" :key="i">· {{ point }}</li></ul></div>
              <div v-if="evalResult.verdict !== 'ungraded'" class="grid gap-4 sm:grid-cols-2 text-xs">
                <div v-if="evalResult.strengths.length" class="space-y-1">
                  <div class="font-medium text-success">已对齐的工程权衡</div>
                  <ul class="space-y-1 text-subtle">
                    <li v-for="(s, i) in evalResult.strengths" :key="i">· {{ s }}</li>
                  </ul>
                </div>
                <div v-if="evalResult.gaps.length" class="space-y-1">
                  <div class="font-medium text-amberink">可继续深挖的边界</div>
                  <ul class="space-y-1 text-subtle">
                    <li v-for="(g, i) in evalResult.gaps" :key="i">· {{ g }}</li>
                  </ul>
                </div>
              </div>

              <div
                v-if="evalResult.verdict !== 'ungraded' && evalResult.rejected_false_gaps?.length"
                class="border-l-2 border-brand bg-brand/[0.06] px-3 py-2 space-y-1 text-xs"
              >
                <div class="font-medium text-brand">对抗复核拦截伪缺口（{{ evalResult.rejected_false_gaps.length }} 条）</div>
                <div v-for="(r, i) in evalResult.rejected_false_gaps" :key="i" class="text-body">
                  · <span class="line-through text-muted">{{ r.gap }}</span> → {{ r.reason }}
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
