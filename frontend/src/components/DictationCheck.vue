<script setup lang="ts">
import { computed } from 'vue'
import { remainingUncertain } from '../interviewSubmission'

const props = defineProps<{ editor?: HTMLTextAreaElement | null; words: string[]; text: string; disabled: boolean }>()
const terms = computed(() => [...new Set(remainingUncertain(props.words, props.text))])

function locate(word: string) {
  const field = props.editor
  if (!field || field.disabled) return
  const repeated = field.value.slice(field.selectionStart,field.selectionEnd) === word
  let start = field.value.indexOf(word, repeated ? field.selectionEnd : 0)
  if (start < 0) start = field.value.indexOf(word)
  if (start < 0) return
  field.focus()
  field.setSelectionRange(start, start + word.length)
}
</script>
<template>
  <div v-if="terms.length" class="dictation-check" role="group" aria-label="核对听写">
    <span>点选核对听写</span>
    <button v-for="word in terms" :key="word" type="button" :disabled="disabled"
      :aria-label="'在草稿中选中'+word" @click="locate(word)">{{word}}</button>
  </div>
</template>
<style scoped>
.dictation-check{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin-top:5px;font-size:13px;color:var(--color-subtle)}
button{background:var(--iv-rose);color:var(--iv-accent);max-width:100%;overflow-wrap:anywhere;border-radius:8px;padding:4px 9px;text-decoration:underline;text-underline-offset:3px}
button:hover{box-shadow:inset 0 0 0 1px currentColor}
</style>
