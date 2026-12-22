<script setup lang="ts">
/** 把反引号里的内容显示成代码。只处理文本，不解析HTML。 */
defineProps<{ text: string }>();
</script>

<template>
  <span class="rich"><template v-for="(part, i) in text.split('`')" :key="i"><code v-if="i % 2">{{ part }}</code><template v-else>{{ part }}</template></template></span>
</template>
