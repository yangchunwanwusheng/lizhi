<script setup lang="ts">
import { onBeforeUnmount, ref } from 'vue'
const props = defineProps<{ text: string; disabled?: boolean }>()
const emit = defineEmits<{ copied: []; failed: [] }>()
const copied = ref(false)
let timer: number
let disposed = false
async function copy() {
  try {
    await navigator.clipboard.writeText(props.text)
  } catch {
    emit('failed')
    return
  }
  if (disposed) return
  emit('copied')
  copied.value = true
  clearTimeout(timer)
  timer = window.setTimeout(() => (copied.value = false), 1500)
}
onBeforeUnmount(() => {
  disposed = true
  clearTimeout(timer)
})
</script>
<template>
  <button class="btn btn-sm" :class="{ 'is-copied': copied }" :disabled="disabled" @click="copy">
    {{ copied ? '已复制' : '复制' }}
  </button>
</template>
