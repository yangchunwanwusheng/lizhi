<script setup lang="ts">
import { setTheme, themeChoice, type ThemeChoice } from '../theme';

const choices: [ThemeChoice, string][] = [['auto', '跟随系统'], ['light', '浅色'], ['dark', '深色']];
</script>

<template>
  <div class="theme-picker" role="group" aria-label="外观">
    <button v-for="[value, label] in choices" :key="value" type="button" :aria-pressed="themeChoice === value" @click="setTheme(value)">{{ label }}</button>
  </div>
</template>
