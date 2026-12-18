<template>
  <svg viewBox="0 0 1440 620" preserveAspectRatio="none">
    <defs>
      <linearGradient id="ribbon">
        <stop stop-color="#6d9bf7" />
        <stop offset=".48" stop-color="#a1bcef" />
        <stop offset="1" stop-color="#ec839c" />
      </linearGradient>
    </defs>
    <path
      v-for="n in 34"
      :key="n"
      :d="
        'M-50 ' +
        (190 + n * 5) +
        ' C240 ' +
        (80 + n * 9) +
        ' 305 ' +
        (690 - n * 3) +
        ' 690 378 S1150 ' +
        (85 + n * 12) +
        ' 1510 ' +
        (265 - n * 4)
      "
      fill="none"
      stroke="url(#ribbon)"
      stroke-width="1"
      opacity=".26"
    />
  </svg>
</template>
