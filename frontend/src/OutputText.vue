<script setup lang="ts">
import { computed, ref } from 'vue'
import { Check, Copy, FileCode2, Terminal } from '@lucide/vue'

const props = defineProps<{
  text: string
  label: string
  kind: 'answer' | 'command' | 'output' | 'file'
  start?: number
  highlight?: number
}>()
const copied = ref<'done' | 'failed' | ''>('')
async function copy() {
  try {
    await navigator.clipboard.writeText(props.text)
    copied.value = 'done'
  } catch {
    copied.value = 'failed'
  }
  window.setTimeout(() => (copied.value = ''), 1750)
}
const lines = computed(() => (props.kind === 'file' ? props.text : props.text.trimEnd()).split('\n'))
const split = (s: string) =>
  s.split(
    /(#[^\n]*|'[^']*'|"[^"]*"|\b(?:if|def|else|import|from|return|in|raise|class|with|continue|for|as|self|assert|not)\b)/g,
  )
const chunks = (s: string) => s.split(/(\x60[^\x60]+\x60|\*\*[^*]+\*\*)/g)
</script>
<template>
  <div :class="['output', kind]">
    <div class="output-head">
      <Terminal v-if="kind === 'command'" /><FileCode2 v-else-if="kind === 'file'" />
      <strong :title="label">{{ label }}</strong>
      <button type="button" class="copy" @click="copy" :aria-label="'复制' + label" :title="'复制' + label">
        <Check v-if="copied === 'done'" /><Copy v-else />{{
          copied === 'done' ? '已复制' : copied === 'failed' ? '请手动复制' : '复制'
        }}
      </button>
    </div>
    <div v-if="kind === 'file'" class="source-code">
      <div v-for="(line, i) in lines" :key="i" :class="{ hit: highlight === i + (start || 1) }">
        <i>{{ i + (start || 1) }}</i><code
          ><span
            v-for="(word, w) in split(line)"
            :key="w"
            :class="w % 2 ? (word.startsWith('#') ? 'comment' : /^[A-Za-z]/.test(word) ? 'kw' : 'str') : ''"
            >{{ word }}</span
          ></code
        >
      </div>
    </div>
    <div v-else-if="kind === 'answer'" class="answer-text">
      <p v-for="(line, i) in lines" :key="i" :class="{ lead: /^#+ /.test(line) }">
        <template v-for="(part, j) in chunks(line.replace(/^#+ /, ''))" :key="j"
          ><code v-if="j % 2 && part.startsWith(String.fromCharCode(96))">{{ part.slice(1, -1) }}</code
          ><b v-else-if="j % 2">{{ part.slice(2, -2) }}</b
          ><template v-else>{{ part }}</template></template
        >
      </p>
    </div>
    <pre v-else><i v-if="kind==='command'" aria-hidden="true">› </i>{{text.trimEnd()}}</pre>
  </div>
</template>
