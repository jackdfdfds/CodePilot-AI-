<script setup lang="ts">
defineProps<{ provider: string }>()
</script>
<template>
  <svg
    class="provider-mark"
    :class="'mark-' + provider"
    viewBox="0 0 32 32"
    fill="currentColor"
    aria-hidden="true"
  >
    <g v-if="provider === 'deepseek'">
      <path
        d="M1 11.8c4.1-.4 6.8 1 8.5 3.5 3.5-6.2 10.1-5.9 15.7-.8-.6-3.8 1.1-6.5 5.5-7.6-.1 2.4-.9 4.3-2.6 5.7 1.7.3 2.7 1.4 3.2 3.4-2 .6-3.6.4-4.8-.3-.7 6.6-4.9 10-11.1 10C9.8 25.7 4.7 22 1 11.8Zm7 4.8c2.1 4.5 7.7 7.6 12.4 5.2-4 .2-5.3-4.2-9.5-5.7-1.1-.3-2.1-.1-2.9.5Z"
        fill-rule="evenodd"
      />
      <circle cx="13.4" cy="15" r="1.1" fill="var(--paper)" />
    </g>
    <g
      v-else-if="provider === 'openai'"
      fill="none"
      stroke="currentColor"
      stroke-width="2.1"
      stroke-linejoin="round"
      stroke-linecap="round"
    >
      <path
        v-for="n in 6"
        :key="n"
        :transform="'rotate(' + 60 * n + ' 16 16)'"
        d="M11 18.9V9.6c0-6.2 7.8-9.2 12.4-4.5"
      />
    </g>
    <g v-else-if="provider === 'anthropic'">
      <path
        v-for="n in 12"
        :key="n"
        :transform="'rotate(' + 30 * n + ' 16 16)'"
        d="m14.4 1.7 3 .2-.5 14.9-2.6.5z"
      />
      <circle cx="16" cy="16" r="4.5" />
    </g>
    <g v-else-if="provider === 'qwen'">
      <path
        v-for="n in 3"
        :key="n"
        :transform="'rotate(' + 120 * n + ' 16 16)'"
        d="M16 1 22 11.5H10l2-3.4h4L14 4.6zM1.7 8.1H10L8 11.5H7.6l5.6 9.8H9.3Z"
      />
    </g>
    <g v-else-if="provider === 'zhipu'">
      <path
        d="M6 5h22l-3.6 5.1H2.5zm3.2 11H17L9.6 26.5H1.8zm5.8 5.4h14.6l-3.5 5.1H11.4zM17.1 11h6.7l-6.3 8.9h-6.8z"
      />
    </g>
    <g v-else-if="provider === 'kimi'">
      <path
        d="M3.8 4.6h5.6v22.8H3.8zM12 14.1c4.3 0 7.9-3.7 8.5-9.5h6.1c-.5 5.4-2.6 9.6-6.3 12l7.5 10.8h-7.1l-5.2-8c-1.2.2-2.5.2-3.5.2z"
      />
      <circle cx="28.1" cy="3.7" r="2.7" fill="#4285ff" />
    </g>
    <path v-else d="m16 2 13 14-13 14L3 16z" />
  </svg>
</template>
