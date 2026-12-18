<script setup lang="ts">
defineProps<{ diff: string }>()
</script>

<template>
  <pre class="max-h-60 overflow-auto rounded-md border border-white/10 bg-[#0C0C0E] p-3 text-xs leading-5"><code><span
    v-for="(line, index) in diff.trimEnd().split('\n')" :key="index" class="block min-h-5 px-1"
    :class="line.startsWith('+') ? 'bg-emerald-950/50 text-emerald-300' : line.startsWith('-') ? 'bg-rose-950/50 text-rose-300' : line.startsWith('@') ? 'text-[#C4B5FD]' : 'text-[#B0B0BA]'"
  >{{ line }}</span></code></pre>
</template>
