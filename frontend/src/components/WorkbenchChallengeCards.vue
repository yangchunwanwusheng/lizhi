<script setup lang="ts">
import { workbenchResultLabel, type WorkbenchChallenge } from '../workbench'

defineProps<{ cards: WorkbenchChallenge[]; focused?: string; error?: string; closed?: boolean }>()
const emit = defineEmits<{ open: [card: WorkbenchChallenge]; retry: [] }>()
</script>

<template>
  <p v-if="error" role="alert">{{ error }} <button class="underline" @click="emit('retry')">重试</button></p>
  <article v-for="card in cards" :id="`wb-interview-${card.challenge_id}`" :key="card.challenge_id" tabindex="-1"
    class="flex flex-wrap items-center justify-between gap-2 rounded-md border border-white/10 bg-[#19191E] p-3"
    :class="{ 'border-[#8B7CF6]': focused === card.challenge_id }">
    <div class="min-w-0 space-y-1">
      <h2 class="font-semibold">{{ card.task.title }} · {{ card.mode === 'code' ? '代码实战' : 'Vibe Coding' }}</h2>
      <p v-if="card.challenge_brief" class="break-words text-[#B0B0BA]">{{ card.challenge_brief }}</p>
      <p v-if="card.result" class="text-[#D0D0D9]">{{ workbenchResultLabel(card.result) }}{{ card.result.feedback ? ' · ' + card.result.feedback : '' }}</p>
      <p v-else-if="closed" class="text-[#B0B0BA]">面试已结束</p>
    </div>
    <button v-if="card.result || !closed" class="btn-secondary rounded px-3 py-1.5" @click="emit('open', card)">
      {{ card.result ? '查看结果' : '开始实战' }}
    </button>
  </article>
</template>
