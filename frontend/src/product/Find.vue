<script setup lang="ts">
/** 找错位的第一页。三种找法各对一处，先点哪个一眼看得出来；有没解决的，接着列在下面。 */
import { computed, onMounted, ref } from 'vue';
import GapList from './GapList.vue';
import { gapBook, mind, type Gap, type Session } from './mind';
import { place } from './route';
import { removing } from './undo';
import { ways } from './ways';
import './mind.css';

type Way = (typeof ways)[number]['page'];
const props = defineProps<{ signed: boolean }>();
const emit = defineEmits<{
  (e: 'enter', page: Way, how: 'try' | 'back' | 'home'): void;
  (e: 'start', value: Session): void;
  (e: 'retell' | 'claim', gap: Gap): void;
}>();
const about = {
  mind: { mine: '你以为的代码', real: '代码真做的事', how: '先猜它会怎么跑，再看它真跑一遍。', taste: '60秒猜一段代码', own: '猜我自己的代码' },
  duel: { mine: '你说出口的话', real: '真跑出来的结果', how: '先押这句站不站得住，再当场跑一遍。', taste: '听面试官说错一句', own: '说我自己的代码' },
  echo: { mine: '你想让人记住的', real: '别人真记住的', how: '先讲一遍项目，再看传到最后剩什么。', taste: '听别人怎么转述你', own: '讲我自己的项目' },
};
const known = ref(!props.signed || gapBook.value.length > 0);
const open = computed(() => gapBook.value.filter((gap) => gap.state !== 'held' && !removing.has('gap:' + gap.id)));
/** 一条错位都没有，也没开过头，就明说从哪个试起。 */
const fresh = computed(() => known.value && !gapBook.value.length && !ways.some((way) => place[way.page].length));
/** 最显眼的按钮只给一处：今天有该再验的就让给它，其次是刚才看到一半的，都没有才从第一种试起。 */
const lead = computed(() => (open.value.some((gap) => gap.due) ? -1 : Math.max(0, ways.findIndex((way) => place[way.page].length))));
const refresh = () => (props.signed ? mind.gaps().catch(() => undefined) : Promise.resolve()).then(() => (known.value = true));
onMounted(refresh);
</script>

<template>
  <main class="lz-board find-home">
    <header class="mind-intro">
      <h1>你以为的，和真实的，差在哪</h1>
      <p>代码实际怎么跑，别人到底听进去什么，常常和你以为的不是一回事。趁面试前先找出来。</p>
    </header>
    <ul class="find-ways">
      <li v-for="(way, i) in ways" :key="way.page" class="lz-card find-way">
        <h2><component :is="way.icon" aria-hidden="true" />{{ way.name }}<small v-if="fresh && !i">先试这个</small></h2>
        <p class="find-pair"><span class="mine">{{ about[way.page].mine }}</span><span class="real">{{ about[way.page].real }}</span></p>
        <p class="find-how">{{ about[way.page].how }}</p>
        <div class="find-go">
          <button :class="i === lead ? 'lz-primary' : 'lz-secondary'" @click="emit('enter', way.page, place[way.page].length ? 'back' : 'try')">
            {{ place[way.page].length ? '回到刚才那段' : about[way.page].taste }}
          </button>
          <button class="lz-link" @click="emit('enter', way.page, 'home')">{{ about[way.page].own }}</button>
        </div>
      </li>
    </ul>
    <GapList v-if="open.length" :gaps="open" :limit="3" title="还没解决的错位" @start="emit('start', $event)" @retell="emit('retell', $event)" @claim="emit('claim', $event)" @changed="refresh" />
  </main>
</template>

<style scoped>
.lz .find-home { display: grid; gap: 24px; }
.lz .find-home .mind-intro { margin-bottom: 0; }
.find-ways { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 20px; }
.lz .find-way { display: grid; grid-template-rows: auto auto 1fr auto; gap: 16px; }
.lz .find-way h2 small { margin-left: auto; padding: 2px 10px; border-radius: 10px; background: var(--lz-sky); color: var(--lz-accent); font-size: 13px; font-weight: 550; letter-spacing: 0; }
/* 两块错开着放。指到这张卡片时对齐，说的就是这一页要做的事。 */
.find-pair { display: grid; font-size: 16px; font-weight: 600; line-height: 1.45; }
.find-pair span { width: 80%; padding: 13px 16px; border-radius: var(--lz-control); transition: transform .36s cubic-bezier(.19, .8, .33, 1); }
.find-pair .mine { background: var(--lz-error-bg); color: var(--lz-error); }
.find-pair .real { justify-self: end; margin-top: -3px; background: var(--lz-success-bg); color: var(--lz-success); }
.find-way:is(:hover, :focus-within) .mine { transform: translateX(12.5%); }
.find-way:is(:hover, :focus-within) .real { transform: translateX(-12.5%); }
.find-how { color: var(--sub); text-wrap: balance; word-break: auto-phrase; }
.find-go { display: grid; gap: 10px; justify-items: center; }
.lz .find-go > :first-child { width: 100%; }
.lz .find-go > :last-child { padding: 5px 10px; }
@media (max-width: 900px) {
  .find-ways { grid-template-columns: minmax(0, 1fr); gap: 14px; }
  .lz .find-way { gap: 12px; }
  .find-pair { font-size: 15px; }
  .find-pair span { padding: 10px 14px; }
  .find-go { grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: 16px; }
}
@media (min-width: 560px) and (max-width: 900px) {
  .lz .find-go > :first-child { width: auto; min-width: 210px; justify-self: start; }
}
</style>
