<script setup lang="ts">
import { brandMark } from '../brand';
defineProps<{ section?: string }>();
</script>
<template>
  <div class="interview-brand">
    <img class="logo" :src="brandMark" width="36" height="38" alt="" />
    <strong>砺知</strong><span>{{ section || '模拟面试' }}</span>
  </div>
</template>
<style scoped>
.interview-brand {
  display: flex;
  align-items: center;
  gap: 9px;
  white-space: nowrap;
}
.logo {
  width: 36px;
  height: 38px;
}
strong {
  font-size: 23px;
  letter-spacing: -0.035em;
}
span {
  border-left: 1px solid var(--lz-line);
  padding-left: 16px;
  margin-left: 8px;
  color: inherit;
  opacity: 0.74;
  font-size: 14px;
  font-weight: 500;
}
@media (max-width: 680px) {
  span {
    display: none;
  }
  .logo {
    width: 30px;
    height: 32px;
  }
  .interview-brand {
    gap: 4px;
  }
  strong {
    font-size: 20px;
  }
}
@media (max-width: 370px) {
  strong {
    display: none;
  }
}
</style>
