<script setup lang="ts">
import { ref, onBeforeUnmount, onMounted, computed } from 'vue'
import { ShieldCheck, Check, ArrowLeft, X } from '@lucide/vue'
import type { Action, Run } from './types'
import { readingRange, actionName } from './present'
const props = defineProps<{ op: Action; run: Run; provider: string; busy: boolean }>()
const emit = defineEmits<{ decide: [allow: boolean, feedback: string] }>()
const ready = ref(false)
const rejecting = ref(false)
const feedback = ref('')
let timer: number | undefined
// Ignore the second click when the next operation replaces the previous button.
onMounted(() => {
  timer = window.setTimeout(() => (ready.value = true), 380)
})
onBeforeUnmount(() => window.clearTimeout(timer))
const hint = computed(() => {
  if (props.op.tool === 'read_file') return readingRange(props.op) + '，最多 8,000 字符'
  return props.op.tool === 'list_files' ? '仅返回相对文件名' : '仅返回命中的路径和行号'
})
</script>
<template>
  <div class="permission-card" aria-live="polite">
    <h3><ShieldCheck />{{ actionName(op) }}</h3>
    <p>{{ hint }}。允许后，结果会发送到 {{ provider }}。</p>
    <details v-if="run.selected_files.length">
      <summary>本次仅限 {{ run.selected_files.length }} 个文件</summary>
      <code v-for="path in run.selected_files" :key="path">{{ path }}</code>
    </details>
    <textarea
      v-if="rejecting"
      v-model="feedback"
      aria-label="拒绝原因"
      placeholder="告诉助手下一步怎么做（选填）"
      rows="2"
      maxlength="300"
    ></textarea>
    <div class="decision">
      <template v-if="rejecting">
        <button class="secondary" :disabled="busy" @click="rejecting = false"><ArrowLeft />返回</button>
        <button class="danger" :disabled="busy" @click="emit('decide', false, feedback.trim())">
          确认拒绝
        </button>
      </template>
      <template v-else>
        <button class="secondary" :disabled="busy" @click="rejecting = true"><X />拒绝</button>
        <button class="primary" :disabled="!ready || busy" @click="emit('decide', true, '')">
          <Check />允许一次
        </button>
      </template>
    </div>
  </div>
</template>
