<script setup lang="ts">
/** 运行结果有时是几百字的一长串。先露两行，要看全再展开。 */
import { computed, ref } from 'vue';
import RichText from './RichText.vue';
const props = defineProps<{ text: string; name?: string }>();
const open = ref(false);
const long = computed(() => props.text.length > 90 || props.text.trim().split('\n').length > 2);
</script>

<template>
  <span class="long-text"><RichText :text="text" :class="{ short: long && !open }" /><button v-if="long" type="button" class="lz-link" :aria-expanded="open" :aria-label="(open ? '收起' : '看全') + (name || '')" @click="open = !open">{{ open ? '收起' : '看全' }}</button></span>
</template>

<style scoped>
.long-text { display: block; min-width: 0; }
.long-text .rich { white-space: pre-wrap; overflow-wrap: anywhere; }
.long-text .short { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow: hidden; }
.lz .long-text button { min-height: 28px; font-size: 13px; }
</style>
