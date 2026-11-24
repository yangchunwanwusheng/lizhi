<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { Layers, GitCommit, Scale, MessageSquareCode } from 'lucide-vue-next'
import { api, type ReferenceCard } from '../api'

const cards = ref<ReferenceCard[]>([])
const activeId = ref('')

onMounted(async () => {
  const res = await api.listReferenceCards()
  cards.value = res.cards
  if (cards.value.length > 0) activeId.value = cards.value[0].id
})

function activeCard() {
  return cards.value.find((c) => c.id === activeId.value) || null
}
</script>

<template>
  <div class="space-y-5">
    <div class="rounded-2xl border border-slate-800 bg-[#101521] p-5 flex flex-wrap items-center justify-between gap-3">
      <div class="space-y-1">
        <div class="flex items-center gap-2 text-base font-bold text-white">
          <Layers class="h-5 w-5 text-indigo-400" />
          <span>openJiuwen 生态标杆架构对照卡</span>
        </div>
        <p class="text-xs text-slate-400">
          基于固定版本源码切片（JiuwenSwarm / Agent Core / HEUwings CodeSearch 社区补丁 / DeepSeek Harness），考查真实工程权衡而非死背框架名。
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

    <div v-if="activeCard()" class="grid gap-5 lg:grid-cols-12">
      <!-- Reference Code Slice -->
      <div class="lg:col-span-7 rounded-2xl border border-slate-800 bg-[#0D111A] overflow-hidden">
        <div class="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 bg-slate-900/70 px-4 py-2.5 text-xs">
          <span class="font-semibold text-cyan-300">{{ activeCard()!.project }}</span>
          <span class="inline-flex items-center gap-1 font-mono text-slate-400">
            <GitCommit class="h-3.5 w-3.5" />
            {{ activeCard()!.commit.slice(0, 12) }} · {{ activeCard()!.license }}
          </span>
        </div>
        <div class="border-b border-slate-800/60 px-4 py-2 font-mono text-[11px] text-slate-400">
          {{ activeCard()!.path }}
        </div>
        <pre class="overflow-x-auto p-4 font-mono text-xs leading-6 text-slate-200"><code>{{ activeCard()!.excerpt }}</code></pre>
      </div>

      <!-- Design Question & Tradeoffs -->
      <div class="lg:col-span-5 space-y-4">
        <div class="rounded-2xl border border-slate-800 bg-[#101521] p-5 space-y-3">
          <h3 class="text-sm font-bold text-white">{{ activeCard()!.title }}</h3>
          <p class="text-xs leading-relaxed text-indigo-200">{{ activeCard()!.design_question }}</p>

          <div class="space-y-2 pt-2">
            <div class="flex items-center gap-1.5 text-xs font-semibold text-amber-300">
              <Scale class="h-3.5 w-3.5" />
              <span>架构权衡与适用边界</span>
            </div>
            <ul class="space-y-1.5 text-xs leading-relaxed text-slate-300">
              <li v-for="(t, i) in activeCard()!.tradeoffs" :key="i">• {{ t }}</li>
            </ul>
          </div>
        </div>

        <div class="rounded-2xl border border-indigo-500/25 bg-indigo-500/10 p-5 space-y-2.5">
          <div class="flex items-center gap-1.5 text-xs font-semibold text-indigo-300">
            <MessageSquareCode class="h-3.5 w-3.5" />
            <span>大厂级对照追问参考</span>
          </div>
          <div
            v-for="(q, i) in activeCard()!.comparison_prompts"
            :key="i"
            class="rounded-xl border border-indigo-500/20 bg-[#090C12]/70 p-3 text-xs leading-relaxed text-slate-200"
          >
            {{ i + 1 }}. {{ q }}
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
