<script setup lang="ts">
import type { ReviewAttempt } from '../api'
import { executionModeLabel } from '../i18n'

defineProps<{ attempts: ReviewAttempt[] }>()

const phaseLabels = {
  practice: '实战练习',
  guided: '提示后练习',
  independent: '独立复测',
  retest_practice: '复测题练习',
}

function attemptResult(attempt: ReviewAttempt) {
  if (attempt.status === 'correct') return '回答正确'
  if (attempt.status === 'incorrect') return '回答有误'
  if (attempt.execution === 'completed') return attempt.passed ? '通过' : '用例未通过'
  if (attempt.execution) return executionModeLabel(attempt.execution)
  return '已记录'
}
</script>

<template>
  <details v-for="attempt in attempts" :key="attempt.id" class="rounded-md border border-white/10 p-3 text-xs">
    <summary class="cursor-pointer font-medium">
      {{ phaseLabels[attempt.review_phase] }} · {{ attempt.title || attempt.task_id || '实战提交' }} ·
      {{ attemptResult(attempt) }}
    </summary>
    <p v-if="attempt.feedback" class="mt-2">{{ attempt.feedback }}</p>
    <ul v-if="attempt.tests?.length" class="mt-2 list-inside list-disc space-y-1">
      <li v-for="(test, index) in attempt.tests" :key="index">
        {{ test.name }} · {{ test.passed ? '通过' : '未通过' }}
        <dl v-if="test.expected_preview || test.actual_preview" class="ml-4 mt-1 space-y-1">
          <div v-if="test.expected_preview"><dt class="inline text-[#A4A4AF]">预期输出 </dt><dd class="inline break-all font-mono">{{ test.expected_preview }}</dd></div>
          <div v-if="test.actual_preview"><dt class="inline text-[#A4A4AF]">实际输出 </dt><dd class="inline break-all font-mono">{{ test.actual_preview }}</dd></div>
        </dl>
      </li>
    </ul>
    <pre v-if="attempt.output" class="mt-2 max-h-56 overflow-auto rounded bg-black/30 p-3"><code>{{ attempt.output }}</code></pre>
    <details v-if="attempt.submitted_source" class="mt-2">
      <summary class="cursor-pointer text-[#C4B5FD]">查看提交代码</summary>
      <pre class="mt-2 max-h-72 overflow-auto rounded bg-black/30 p-3"><code>{{ attempt.submitted_source }}</code></pre>
    </details>
  </details>
</template>
