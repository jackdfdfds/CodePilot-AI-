<script setup lang="ts">
// Two crossing bundles drawn as strokes so the mark stays sharp at every scale.
const curves = Array.from({ length: 17 }, (_, i) => {
  const t = i / 16
  return (
    'M 0 ' +
    (54 + 6 * t) +
    ' C 58 ' +
    (68 - 34 * t) +
    ' 78 ' +
    (34 - 39 * t) +
    ' 125 ' +
    (60 - 26 * t) +
    ' S 179 ' +
    (122 - 83 * t) +
    ' 222 ' +
    (39 + 23 * t) +
    ' S 281 ' +
    (24 + 75 * t) +
    ' 313 ' +
    (47 + 11 * t) +
    ' Q 334 ' +
    (59 + 3 * t) +
    ' 360 55'
  )
})
</script>
<template>
  <svg viewBox="0 0 360 108" class="signal" aria-hidden="true" fill="none">
    <defs>
      <linearGradient id="signal-paint" x1="0%" x2="100%">
        <stop stop-color="currentColor" stop-opacity="0" />
        <stop offset=".24" stop-color="currentColor" stop-opacity=".82" />
        <stop offset=".48" stop-color="var(--crest)" />
        <stop offset=".7" stop-color="currentColor" />
        <stop offset="1" stop-color="currentColor" stop-opacity="0" />
      </linearGradient>
    </defs>
    <g stroke="url(#signal-paint)" stroke-width="1.18">
      <path v-for="(d, i) in curves" :key="i" :d="d" :opacity="1 - 0.02 * i" />
    </g>
  </svg>
</template>
