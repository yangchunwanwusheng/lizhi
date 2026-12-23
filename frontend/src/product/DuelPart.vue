<script setup lang="ts">
/** 一句话的结论。站得住指出是哪一行撑着，站不住摆出照你说的应当怎样、真跑出来怎样，拿不准就问本人。真实表现和假设的写法始终分开标。 */
import { computed, ref } from 'vue';
import { Check, LoaderCircle, Play } from 'lucide-vue-next';
import OutcomeView from './OutcomeView.vue';
import RichText from './RichText.vue';
import { heard, kindText, shaky, stepText, type Part } from './duel';

const props = defineProps<{ part: Part; open: boolean; kept: boolean; busy: string }>();
const emit = defineEmits<{ (e: 'toggle'): void; (e: 'run', scenario: number): void; (e: 'scope', covers: boolean): void; (e: 'keep'): void }>();
const proof = computed(() => props.part.proof?.[0]);
const should = computed(() => proof.value?.should || props.part.should || '');
const all = ref(false);
const trail = computed(() => (props.part.records || []).slice(0, all.value ? undefined : 2));
const joined = (texts: string[]) => texts.join('，');
/** 先摆现在的写法，再摆改成什么。 */
const swap = computed(() => (props.part.mend?.diff || []).filter((l) => l.kind !== 'same').sort((a, b) => Number(a.kind === 'mine') - Number(b.kind === 'mine')));
/** 一句话最多排除三种情形，再多就该换个说法了。 */
const narrowable = computed(() => proof.value && (props.part.spared?.length || 0) < 3);
</script>

<template>
  <li class="duel-part" :data-kind="part.kind" :class="{ open }">
    <button class="duel-say" :aria-expanded="open" :disabled="part.kind === 'pending'" @click="emit('toggle')">
      <em><LoaderCircle v-if="part.kind === 'pending'" class="spin" />{{ kindText[part.kind] }}</em><b>{{ part.text }}</b>
    </button>
    <p v-if="part.kind === 'pending'" class="lz-note" role="status">{{ stepText(part) }}</p>
    <div v-else-if="open" class="duel-why">
      <p v-if="part.spared?.length" class="duel-spared">按你的意思，不算<template v-for="(text, i) in part.spared" :key="text"><template v-if="i">，也不算</template><RichText :text="text" /></template>。{{ part.kind === 'holds' ? '面试时把这个前提说出口。' : '' }}</p>
      <template v-if="part.kind === 'holds'">
        <p>真的跑了{{ part.tried }}种情形，{{ part.fits === part.tried ? '每一种都和你说的一样' : '其中' + part.fits + '种正是你说的这回事，都对得上' }}。<template v-if="part.designed">有{{ part.designed }}种是检查员专门为这句话设计的。</template></p>
        <div v-for="prop in part.props?.slice(0, 1)" :key="prop.line" class="duel-prop">
          <p><b>靠第{{ prop.line }}行撑着。</b>被追问“你怎么保证的”，就指这一行。</p>
          <p><span class="duel-if">假设的写法</span>如果<RichText :text="prop.belief" />，那么<RichText :text="joined(prop.conditions)" />时，会变成<RichText :text="prop.example" />。</p>
        </div>
        <p v-if="!part.props?.length" class="lz-note">没能指出是哪一行撑着它：试过的改动里，没有一处会让这句话不成立。</p>
        <details v-for="ask in part.unsaid" :key="ask.scenario" class="duel-unsaid">
          <summary><span>对方可能接着问</span>要是<RichText :text="joined(ask.conditions)" />呢？</summary>
          <OutcomeView :value="ask.view" />
          <button class="lz-link" :disabled="!!busy" @click="emit('run', ask.scenario)"><Play />{{ busy === 'run' ? '正在执行…' : '现场跑一遍' }}</button>
        </details>
      </template>

      <template v-else-if="shaky(part)">
        <p v-if="part.kind === 'partial'">有{{ part.fits }}种情形和你说的一样，下面这种例外。把前提一起说出来，就站得住了。</p>
        <div v-if="proof" class="duel-proof">
          <h3>{{ part.kind === 'partial' ? '例外的情形' : '推翻它的情形' }}</h3>
          <ul class="mind-when"><li v-for="text in proof.conditions" :key="text"><RichText :text="text" /></li></ul>
          <template v-if="should"><h3>照你说的</h3><p class="duel-should"><RichText :text="should" /></p></template>
          <h3>真跑出来</h3>
          <OutcomeView :value="proof.view" />
          <p v-if="proof.remark" class="lz-note">{{ proof.remark }}。</p>
          <button class="lz-link" :disabled="!!busy" @click="emit('run', proof.scenario)"><Play />{{ busy === 'run' ? '正在执行…' : '现场跑一遍' }}</button>
        </div>
        <div v-if="part.mend" class="duel-mend">
          <h3>要让这句话成立，第{{ part.mend.line }}行得换一种写法</h3>
          <div class="duel-swap">
            <p v-for="(line, i) in swap" :key="i" :data-to="line.kind === 'mine'"><span>{{ line.kind === 'mine' ? '改成' : '现在' }}</span><code>{{ line.text.trim() || '（空行）' }}</code></p>
          </div>
        </div>
      </template>

      <template v-else-if="part.kind === 'ask' && proof">
        <p>你说的这句话，也包括下面这种情形吗？意思由你定，结果由代码定。</p>
        <ul class="mind-when"><li v-for="text in proof.conditions" :key="text"><RichText :text="text" /></li></ul>
        <OutcomeView :value="proof.view" />
        <p v-if="should" class="lz-note">要是包括，照你说的应当是：<RichText :text="should" /></p>
        <div class="lz-row duel-scope">
          <button class="lz-secondary" :disabled="!!busy" @click="emit('scope', true)">包括这种</button>
          <button class="lz-secondary" :disabled="!!busy" @click="emit('scope', false)">不包括，我说的不是这种</button>
        </div>
      </template>

      <template v-else-if="part.kind === 'unclear'">
        <p v-if="part.doubted">审读员读代码时起了疑，但跑出来的结果里没有一条能证明它错，所以不说你错。换个更具体的说法，再核一遍。</p>
        <p v-else>跑过的{{ part.tried }}种情形都没说到这句话的点子上，证明不了它，也推翻不了它。换个更具体的说法，再核一遍。</p>
        <p v-if="part.doubted && part.because" class="lz-note">起疑的地方：<RichText :text="part.because" /></p>
      </template>
      <p v-else-if="part.kind === 'opinion'">这属于{{ part.about || '评价' }}，跑一遍代码看不出对错。被问到时，准备好别的依据。</p>
      <p v-else-if="part.kind === 'unchecked'">{{ part.said ? part.said + '。' : '这次没找到能核对它的办法，不代表它是错的。' }}被问到时，准备好别的依据。</p>
      <p v-else>检查员中途断开了。其他句子的结论不受影响，可以把这句再说一遍。</p>

      <div v-if="shaky(part)" class="lz-row duel-foot">
        <span v-if="kept" class="duel-kept"><Check />已记进错位清单，明天面试官会拿它再考你</span>
        <button v-else class="lz-link" :disabled="!!busy" @click="emit('keep')">{{ busy === 'keep' ? '正在记…' : '记下来，明天再考我' }}</button>
        <button v-if="narrowable" class="lz-link" :disabled="!!busy" @click="emit('scope', false)">我说的不包括这种情形</button>
      </div>

      <details v-if="part.records?.length" class="duel-how">
        <summary>这是怎么查的</summary>
        <p v-if="part.because">审读员读完代码的说法：<RichText :text="part.because" /></p>
        <p>下面都是程序真的跑出来的。看结果的几位没看过代码，不知道哪一条来自真实代码，也不知道别人怎么想。</p>
        <section v-for="(group, i) in trail" :key="i">
          <h4><RichText :text="group.conditions.join('，') || '什么都不特别安排'" /></h4>
          <ul><li v-for="r in group.rows" :key="r.text"><em :data-real="r.real">{{ r.real ? '真实代码' : '改掉一处' }}</em><RichText :text="r.text" /><small>{{ heard(r.votes) }}</small></li></ul>
        </section>
        <button v-if="!all && part.records.length > trail.length" class="lz-link" @click="all = true">还有{{ part.records.length - trail.length }}种情形</button>
      </details>
    </div>
  </li>
</template>
