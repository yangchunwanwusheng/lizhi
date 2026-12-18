<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ArrowRight, Plus, X } from 'lucide-vue-next'
const value = defineModel<string>({required:true})
defineProps<{disabled:boolean}>()
const entry = ref('')
const paths = computed(() => value.value.split('\n').filter(Boolean))
function add() {
  const path = entry.value.split(/->|→/).map(s=>s.trim()).filter(Boolean).join(' → ')
  if (!path || path.length+value.value.length>=2500) return
  value.value = [...paths.value,path].join('\n')
  entry.value=''
}
function drop(index:number) { value.value=paths.value.filter((_,i)=>i!==index).join('\n') }
watch(value, v=>{if(!v) entry.value=''})
</script>
<template>
  <fieldset :disabled="disabled">
    <legend>设计白板</legend>
    <p>用箭头连接组件，每行代表一条路径。添加的路径会和回答一同提交。</p>
    <div class="paths" v-for="(line,i) in paths" :key="i">
      <template v-for="(node,j) in line.split(' → ')" :key="j">
        <ArrowRight v-if="j"/><span>{{node}}</span>
      </template>
      <button @click="drop(i)" :aria-label="'移除路径'+(i+1)"><X/></button>
    </div>
    <div class="edit">
      <input v-model="entry" aria-label="组件路径" placeholder="入口 -> 检索 -> 排序 -> 回复" maxlength="300"
        @keydown.enter.prevent="!$event.isComposing && add()"/>
      <button @click="add" class="btn-secondary" :disabled="!entry.trim() || entry.length+value.length>=2500"><Plus/>添加路径</button>
    </div>
  </fieldset>
</template>
<style scoped>
fieldset{margin-top:18px;border:1px solid var(--color-edge);border-radius:11px;padding:12px 15px;font-size:13px}
legend{font-weight:600;padding:0 5px}p{color:var(--color-subtle);margin:0 0 12px}
.paths,.edit{display:flex;gap:8px;align-items:center;margin-top:9px}.paths{flex-wrap:wrap}
.paths span{padding:7px 12px;background:var(--color-mint);color:var(--color-brand);border-radius:7px}
button{margin-left:auto}svg{width:15px;height:15px}input{border:1px solid var(--color-edge);border-radius:7px;min-width:0;flex:1;padding:8px}
</style>
