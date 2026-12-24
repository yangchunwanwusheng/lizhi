<script setup lang="ts">
/** 一排代码片段，点哪个看哪个，再点一次收起。代码只展开这一层。 */
import { computed, ref, useId } from 'vue';

export type CodePiece = { label: string; text: string; diff?: boolean; note?: string; href?: string; link?: string };
const props = defineProps<{ pieces: CodePiece[]; name: string }>();
const open = ref(-1);
const id = useId();
const piece = computed(() => props.pieces[open.value]);
const lines = computed(() => piece.value?.text.trimEnd().split('\n') || []);
const tone = (line: string) => /^(\+\+\+|---)/.test(line) ? undefined : line[0] === '+' ? 'add' : line[0] === '-' ? 'cut' : undefined;
</script>

<template>
  <div v-if="pieces.length" class="code-tabs" role="group" :aria-label="name">
    <button v-for="(item, i) in pieces" :key="i" type="button" :aria-expanded="open === i" :aria-controls="id" @click="open = open === i ? -1 : i">{{ item.label }}</button>
    <div v-show="piece" :id="id">
      <template v-if="piece">
        <p v-if="piece.note" class="lz-note">{{ piece.note }}</p>
        <pre v-if="piece.diff" tabindex="0"><span v-for="(line, i) in lines" :key="i" :class="tone(line)">{{ line + '\n' }}</span></pre>
        <pre v-else tabindex="0">{{ piece.text }}</pre>
        <a v-if="piece.href" class="lz-link" :href="piece.href" target="_blank" rel="noopener noreferrer">{{ piece.link }}</a>
      </template>
    </div>
  </div>
</template>

<style scoped>
.code-tabs { display: flex; flex-wrap: wrap; gap: 6px; margin: 10px 0; }
.lz .code-tabs > button { min-height: 34px; max-width: 100%; padding: 5px 12px; border: 1px solid var(--line); border-radius: var(--lz-compact); background: var(--lz-paper); color: var(--sub); font-size: 13px; text-align: left; overflow-wrap: anywhere; }
.lz .code-tabs > button:hover { color: var(--ink); border-color: var(--lz-choice-border); }
.lz .code-tabs > button[aria-expanded='true'] { border-color: var(--lz-choice-border); background: var(--lz-sky); color: var(--lz-accent); font-weight: 600; }
.code-tabs > div { flex: 1 0 100%; min-width: 0; }
.code-tabs pre { max-height: 420px; margin: 4px 0; overflow: auto; }
.code-tabs .add { color: var(--lz-success); }
.code-tabs .cut { color: var(--lz-error); }
</style>
