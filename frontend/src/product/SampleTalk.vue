<script setup lang="ts">
/** 录下来的对话。左边是两边说的话，右边写面试官这一句为什么这样说。 */
import { AudioLines } from 'lucide-vue-next';
import CheckCard from './CheckCard.vue';
import { PLACE, plainDiff } from './probeDiff';
import RichText from './RichText.vue';
import { clock, lasted, type Scene } from './sample';
import SpeechTag from './SpeechTag.vue';
/** rerun是能亲手再跑一遍的那句原话，说到它的地方给一个入口。 */
defineProps<{ scenes: Scene[]; prefix: string; active?: string; rerun?: string }>();
defineEmits<{ rerun: [] }>();
</script>

<template>
  <section v-for="scene in scenes" :key="scene.id" class="scene" :aria-labelledby="prefix + scene.id">
    <h3 :id="prefix + scene.id">{{ scene.title }}<small>{{ scene.host }}<template v-if="scene.seconds"> · {{ lasted(scene.seconds) }}</template></small></h3>
    <details v-if="scene.code?.unified_diff" class="lz-source" open>
      <summary>这一段屏幕上放着{{ scene.code.path }}，题目改了一行</summary>
      <pre tabindex="0" aria-label="题目里的代码"><span v-for="(row, i) in plainDiff(scene.code.unified_diff, scene.code.line_start)" :key="i"
        :class="{ add: row.startsWith('+'), removed: row.startsWith('-'), where: PLACE.test(row) }">{{ row + '\n' }}</span></pre>
    </details>
    <ol>
      <li v-for="line in scene.lines" :id="prefix + line.id" :key="line.id" :class="[line.who, { on: active === prefix + line.id }]" tabindex="-1">
        <div class="said">
          <p class="who">
            <AudioLines v-if="line.who === 'host'" aria-hidden="true" /><b>{{ line.who === 'host' ? '面试官' : '候选人' }}</b>
            <span v-if="line.order">第{{ line.order }}问</span><time v-if="line.at">{{ clock(line.at) }}</time>
            <SpeechTag v-if="line.speech" :speech="line.speech" />
            <em v-if="line.fresh">照新问法问的</em>
            <em v-if="line.assisted">提示后答出</em>
          </p>
          <p class="words" :class="{ pressed: line.pressed }"><RichText :text="line.text" /></p>
          <CheckCard v-if="line.check" :check="line.check" />
          <button v-if="rerun && line.check?.quote === rerun" class="lz-link again" @click="$emit('rerun')">不信？自己再跑一遍</button>
        </div>
        <div v-if="line.notes.length" class="notes">
          <p v-for="note in line.notes" :key="note.title" :class="{ flaw: note.flaw }"><b>{{ note.title }}</b>{{ note.text }}</p>
        </div>
      </li>
    </ol>
    <p v-if="scene.left" class="left">这一问没有答，进了下一段。</p>
  </section>
</template>

<style scoped>
.scene + .scene { margin-top: 34px; }
.scene h3 { display: flex; flex-wrap: wrap; align-items: baseline; gap: 2px 12px; margin: 0 0 14px; font-size: 18px; }
.scene h3 small { color: var(--lz-sub); font-size: 14px; font-weight: 450; }
/* 第二场收在卡片里，卡片给pre和summary的底色、字色在这块深底上看不清，这里都还原。 */
.scene .lz-source { width: auto; max-width: 720px; margin: 0 0 16px; color: #edf2ff; }
.scene .lz-source summary:hover { color: inherit; }
.scene .lz-source pre { max-height: none; margin: 0; padding: 12px 18px; border-radius: 0; background: none; }
.scene .lz-source .where { color: #a9b6d1; }
.scene ol { display: grid; gap: 16px; margin: 0; padding: 0; list-style: none; }
.scene li { display: grid; grid-template-columns: minmax(0, 720px) minmax(0, 1fr); gap: 0 34px; align-items: start; scroll-margin-block: 130px 60px; border-radius: 16px; outline: none; }
.said { min-width: 0; max-width: 720px; }
.who { display: flex; flex-wrap: wrap; align-items: center; gap: 2px 10px; margin: 0 0 4px; color: var(--lz-sub); font-size: 13px; }
.who b { font-weight: 600; }
.who svg { width: 15px; height: 15px; margin-right: -4px; color: var(--lz-accent); }
.who time { font-variant-numeric: tabular-nums; }
.who em { padding: 1px 9px; border-radius: 8px; background: var(--lz-sky); color: var(--lz-accent); font-style: normal; }
.words { margin: 0; font-size: 16px; line-height: 1.75; overflow-wrap: anywhere; }
.guest .words { width: fit-content; max-width: 100%; padding: 9px 16px 10px; border-radius: 4px 16px 16px; background: var(--lz-paper); box-shadow: inset 0 0 0 1px var(--lz-line); }
.guest .pressed { background: none; box-shadow: none; padding: 0; color: var(--lz-sub); }
.said .check-card { margin-top: 10px; }
.lz .again { min-height: 36px; margin-top: 4px; font-size: 14px; }
.notes { position: relative; display: grid; gap: 10px; padding: 3px 0 3px 16px; border-left: 3px solid var(--lz-choice-border); color: var(--lz-ink-2); font-size: 14px; line-height: 1.65; }
.notes p { margin: 0; text-wrap: pretty; }
.notes b { display: block; color: var(--lz-accent); font-weight: 600; }
.notes .flaw b { color: var(--lz-warning); }
.on .notes { background: var(--lz-sky); border-radius: 0 12px 12px 0; }
.left { margin: 10px 0 0; color: var(--lz-sub); font-size: 14px; }
@media (max-width: 980px) {
  .scene li { grid-template-columns: minmax(0, 1fr); gap: 10px; }
  .notes { max-width: 720px; }
}
</style>
