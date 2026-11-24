<script setup lang="ts">
import { ref, computed, watch, onMounted } from 'vue'
import {
  Layers,
  GitCommit,
  Scale,
  MessageSquareCode,
  Code2,
  Send,
  Loader2,
  ShieldCheck,
  AlertTriangle,
  CheckCircle2,
} from 'lucide-vue-next'
import {
  api,
  type ReferenceCard,
  type EvidenceSpan,
  type VerificationResult,
  type WorkflowTraceStep,
} from '../api'

const props = defineProps<{
  missionId: string
  userEvidence: EvidenceSpan[]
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

onMounted(async () => {
  const res = await api.listReferenceCards()
  cards.value = res.cards
  if (cards.value.length > 0) activeId.value = cards.value[0].id
  syncSnippetFromEvidence()
})

watch(
  () => props.userEvidence,
  () => syncSnippetFromEvidence(),
  { deep: true },
)

watch(activeId, () => {
  selectedPromptIdx.value = 0
  evalResult.value = null
  evalError.value = ''
})

function syncSnippetFromEvidence() {
  if (props.userEvidence.length > 0) {
    const idx = Math.min(selectedEvidenceIdx.value, props.userEvidence.length - 1)
    selectedEvidenceIdx.value = idx
    const ev = props.userEvidence[idx]
    userSnippet.value = `# 来自你的仓库: ${ev.path}:${ev.line_start}-${ev.line_end} (${ev.symbol})\n${ev.excerpt}`
  } else if (!userSnippet.value) {
    userSnippet.value =
      '# 可先运行「60 秒极速体检」自动带入你的仓库片段，或直接粘贴你的实现代码进行双栏对照：\n' +
      'def dispatch_task(task, tools):\n' +
      '    # 在此粘贴你的路由 / RAG / Worker 实现\n' +
      '    return tools[task["name"]](task["args"])'
  }
}

function selectUserEvidence(idx: number) {
  selectedEvidenceIdx.value = idx
  const ev = props.userEvidence[idx]
  if (ev) {
    userSnippet.value = `# 来自你的仓库: ${ev.path}:${ev.line_start}-${ev.line_end} (${ev.symbol})\n${ev.excerpt}`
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
  evalError.value = ''
  try {
    const res = await api.evalReference({
      mission_id: props.missionId || null,
      card_id: activeCard.value.id,
      user_snippet: userSnippet.value,
      question: activeQuestion.value,
      answer: answerText.value,
    })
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
  <div class="space-y-5">
    <!-- Header Selector -->
    <div class="rounded-2xl border border-slate-800 bg-[#101521] p-5 flex flex-wrap items-center justify-between gap-3">
      <div class="space-y-1">
        <div class="flex items-center gap-2 text-base font-bold text-white">
          <Layers class="h-5 w-5 text-indigo-400" />
          <span>你的代码 vs openJiuwen 标杆架构双栏对照</span>
        </div>
        <p class="text-xs text-slate-400">
          左栏加载你项目中的真实检索代码切片（或自由粘贴），右栏对照 JiuwenSwarm / Agent Core / HEUwings CodeSearch 社区补丁 / DeepSeek Harness 源码切片，回答架构权衡并接受 Critic-Verifier 双审。
        </p>
      </div>
      <div class="flex flex-wrap gap-2">
        <button
          v-for="c in cards"
          :key="c.id"
          @click="activeId = c.id"
          class="rounded-lg border px-3 py-1.5 text-xs font-medium transition cursor-pointer"
          :class="
            activeId === c.id
              ? 'border-indigo-400/60 bg-indigo-500/20 text-indigo-200'
              : 'border-slate-700 bg-slate-900 text-slate-400 hover:text-slate-200'
          "
        >
          {{ c.project.split('/')[1]?.trim() || c.project }}
        </button>
      </div>
    </div>

    <!-- True Dual-Pane Side-by-Side Comparison -->
    <div v-if="activeCard" class="grid gap-5 lg:grid-cols-12">
      <!-- Left Pane: User's Own Retrieved Code -->
      <div class="lg:col-span-6 rounded-2xl border border-slate-800 bg-[#0D111A] overflow-hidden flex flex-col">
        <div class="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 bg-slate-900/70 px-4 py-2.5 text-xs">
          <span class="inline-flex items-center gap-1.5 font-semibold text-emerald-300">
            <Code2 class="h-3.5 w-3.5" />
            你的仓库真实代码切片（可切换 / 可编辑）
          </span>
          <span class="font-mono text-[11px] text-slate-400">
            {{ userEvidence.length > 0 ? `已关联 ${userEvidence.length} 处取证` : '自由粘贴模式' }}
          </span>
        </div>

        <div v-if="userEvidence.length > 0" class="flex flex-wrap gap-1.5 border-b border-slate-800/70 bg-[#0A0E16] px-3 py-2">
          <button
            v-for="(ev, idx) in userEvidence.slice(0, 6)"
            :key="`${ev.path}-${ev.symbol}-${idx}`"
            @click="selectUserEvidence(idx)"
            class="rounded-md border px-2 py-0.5 font-mono text-[10px] transition cursor-pointer"
            :class="
              selectedEvidenceIdx === idx
                ? 'border-emerald-400/50 bg-emerald-500/15 text-emerald-200'
                : 'border-slate-800 bg-slate-900/70 text-slate-400 hover:text-slate-200'
            "
          >
            {{ ev.symbol }} ({{ ev.path.split('/').pop() }})
          </button>
        </div>

        <textarea
          v-model="userSnippet"
          spellcheck="false"
          rows="14"
          class="code-editor flex-1 w-full bg-[#090C12] p-4 font-mono text-xs leading-6 text-emerald-100 focus:outline-none resize-y"
        />
      </div>

      <!-- Right Pane: openJiuwen Reference Code Slice -->
      <div class="lg:col-span-6 rounded-2xl border border-indigo-500/30 bg-[#0D111A] overflow-hidden flex flex-col">
        <div class="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 bg-indigo-950/35 px-4 py-2.5 text-xs">
          <span class="font-semibold text-cyan-300">{{ activeCard.project }}</span>
          <span class="inline-flex items-center gap-1 font-mono text-slate-400">
            <GitCommit class="h-3.5 w-3.5" />
            {{ activeCard.commit.slice(0, 12) }} · {{ activeCard.license }}
          </span>
        </div>
        <div class="border-b border-slate-800/60 px-4 py-2 font-mono text-[11px] text-slate-400">
          {{ activeCard.path }}
        </div>
        <pre class="flex-1 overflow-x-auto p-4 font-mono text-xs leading-6 text-slate-200"><code>{{ activeCard.excerpt }}</code></pre>
      </div>
    </div>

    <!-- Tradeoff Matrix + Interactive Critic-Verifier Evaluation -->
    <div v-if="activeCard" class="grid gap-5 lg:grid-cols-12">
      <!-- Tradeoffs & Prompts -->
      <div class="lg:col-span-5 space-y-4">
        <div class="rounded-2xl border border-slate-800 bg-[#101521] p-5 space-y-3">
          <h3 class="text-sm font-bold text-white">{{ activeCard.title }}</h3>
          <p class="text-xs leading-relaxed text-indigo-200">{{ activeCard.design_question }}</p>

          <div class="space-y-2 pt-2">
            <div class="flex items-center gap-1.5 text-xs font-semibold text-amber-300">
              <Scale class="h-3.5 w-3.5" />
              <span>架构权衡与适用边界</span>
            </div>
            <ul class="space-y-1.5 text-xs leading-relaxed text-slate-300">
              <li v-for="(t, i) in activeCard.tradeoffs" :key="i">• {{ t }}</li>
            </ul>
          </div>
        </div>

        <div class="rounded-2xl border border-indigo-500/25 bg-indigo-500/10 p-4 space-y-2">
          <div class="flex items-center gap-1.5 text-xs font-semibold text-indigo-300">
            <MessageSquareCode class="h-3.5 w-3.5" />
            <span>点选大厂级对照追问（点击切换右侧作答题目）</span>
          </div>
          <button
            v-for="(q, i) in activeCard.comparison_prompts"
            :key="i"
            @click="selectedPromptIdx = i; evalResult = null"
            class="w-full text-left rounded-xl border p-3 text-xs leading-relaxed transition cursor-pointer"
            :class="
              selectedPromptIdx === i
                ? 'border-cyan-400/60 bg-cyan-500/15 text-white'
                : 'border-indigo-500/20 bg-[#090C12]/70 text-slate-300 hover:border-indigo-400/40'
            "
          >
            {{ i + 1 }}. {{ q }}
          </button>
        </div>
      </div>

      <!-- Interactive Comparison Answer + Critic-Verifier Dual Review -->
      <div class="lg:col-span-7 space-y-4">
        <div class="rounded-2xl border border-slate-800 bg-[#101521] p-5 space-y-3">
          <div class="text-xs font-semibold text-cyan-300">当前对照追问：</div>
          <p class="rounded-xl border border-cyan-500/20 bg-[#090C12] p-3 text-xs leading-relaxed text-slate-100">
            {{ activeQuestion }}
          </p>

          <textarea
            v-model="answerText"
            rows="5"
            placeholder="对比左侧你的代码与右侧 openJiuwen 标杆实现，说明你在状态隔离 / 并发锁 / 契约边界 / 成本上的取舍与改造方案..."
            class="w-full rounded-xl border border-slate-800 bg-[#090C12] p-3 text-xs leading-relaxed text-slate-100 placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
          />

          <div class="flex flex-wrap items-center justify-between gap-2">
            <span v-if="evalError" class="text-xs text-rose-400">{{ evalError }}</span>
            <span v-else class="text-[11px] text-slate-500">提交后写入证据库，并由 2-Stage Critic-Verifier 核验权衡深度</span>
            <button
              @click="submitComparison"
              :disabled="evaluating || !answerText.trim()"
              class="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-indigo-500 to-cyan-500 px-4 py-2 text-xs font-semibold text-slate-950 hover:brightness-110 disabled:opacity-50 cursor-pointer"
            >
              <Loader2 v-if="evaluating" class="h-3.5 w-3.5 animate-spin" />
              <Send v-else class="h-3.5 w-3.5" />
              <span>{{ evaluating ? '双审对照评估中...' : '提交架构对照评估' }}</span>
            </button>
          </div>
        </div>

        <!-- Evaluation Verdict Card -->
        <div v-if="evalResult" class="rounded-2xl border border-slate-800 bg-[#101521] p-5 space-y-3">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex items-center gap-2 text-sm font-bold text-white">
              <ShieldCheck class="h-4 w-4 text-emerald-400" />
              <span>架构对照双审结论</span>
            </div>
            <span
              class="rounded-full border px-2.5 py-0.5 text-[11px] font-semibold"
              :class="
                evalResult.verdict === 'supported' || evalResult.verdict === 'pass'
                  ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300'
                  : evalResult.verdict === 'premise_corrected' || evalResult.verdict === 'premise_flawed'
                    ? 'border-cyan-500/40 bg-cyan-500/15 text-cyan-300'
                    : evalResult.verdict === 'contradicted'
                      ? 'border-rose-500/40 bg-rose-500/15 text-rose-300'
                      : 'border-amber-500/40 bg-amber-500/15 text-amber-300'
              "
            >
              {{ evalResult.verdict }}
            </span>
          </div>

          <p class="text-xs leading-relaxed text-slate-200">{{ evalResult.summary }}</p>

          <div class="grid gap-3 md:grid-cols-2">
            <div v-if="evalResult.strengths.length" class="rounded-xl border border-emerald-500/20 bg-emerald-500/5 p-3 space-y-1">
              <div class="flex items-center gap-1 text-[11px] font-semibold text-emerald-300">
                <CheckCircle2 class="h-3.5 w-3.5" />
                <span>已对齐的工程权衡</span>
              </div>
              <ul class="space-y-1 text-xs text-slate-200">
                <li v-for="(s, i) in evalResult.strengths" :key="i">• {{ s }}</li>
              </ul>
            </div>
            <div v-if="evalResult.gaps.length" class="rounded-xl border border-amber-500/25 bg-amber-500/5 p-3 space-y-1">
              <div class="flex items-center gap-1 text-[11px] font-semibold text-amber-300">
                <AlertTriangle class="h-3.5 w-3.5" />
                <span>可继续深挖的边界</span>
              </div>
              <ul class="space-y-1 text-xs text-slate-200">
                <li v-for="(g, i) in evalResult.gaps" :key="i">• {{ g }}</li>
              </ul>
            </div>
          </div>

          <div v-if="evalResult.rejected_false_gaps.length" class="rounded-xl border border-cyan-500/30 bg-cyan-500/10 p-3 space-y-1">
            <div class="text-[11px] font-semibold text-cyan-300">Critic 拦截伪缺口 ({{ evalResult.rejected_false_gaps.length }})</div>
            <div v-for="(r, i) in evalResult.rejected_false_gaps" :key="i" class="text-[11px] text-slate-200">
              • <span class="line-through text-slate-400">{{ r.gap }}</span> → {{ r.reason }}
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
