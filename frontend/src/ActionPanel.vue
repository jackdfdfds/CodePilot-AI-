<script setup lang="ts">
import { computed, nextTick, ref, useId } from 'vue'
import { ShieldCheck, Check, MessageSquarePlus, X } from '@lucide/vue'
import type { Action, Decision, Run } from './types'
import { selectedScope } from './scope'
import { readingRange, actionName } from './present'
const props = defineProps<{ op: Action; run: Run; provider: string; busy: boolean }>()
const emit = defineEmits<{ decide: [action: string, decision: Decision] }>()
const editing = ref(false)
const scopeId = useId()
const feedback = ref('')
const field = ref<HTMLTextAreaElement>()
const hint = computed(() => {
  if (props.op.tool === 'read_file') return readingRange(props.op) + '，最多 8,000 字符'
  if (props.op.mode === 'smart') return '在本机检索，仅返回路径、符号和行号'
  return props.op.tool === 'list_files' ? '仅返回相对文件名' : '仅返回命中的路径和行号'
})
function toggleFeedback() {
  editing.value = !editing.value
  if (editing.value) nextTick(() => field.value?.focus())
}
function decide(event: MouseEvent, decision: Decision) {
  if (props.busy || event.detail > 1) return
  emit('decide', props.op.id, decision)
}
</script>
<template>
  <div class="permission-card" aria-live="polite">
    <h3><ShieldCheck />{{ actionName(op) }}</h3>
    <p>{{ hint }}。允许后，结果会发送到 {{ provider }}。</p>
    <div class="grant-scope" :id="scopeId">
      选“本次都允许”后，{{ provider }} 可在本次提问中查看目录、搜索和读取{{
        run.selected_files.length ? selectedScope(run.selected_files) : '整个项目的可用文件'
      }}。
    </div>
    <details v-if="run.selected_files.length">
      <summary>查看所选范围</summary>
      <code v-for="path in run.selected_files" :key="path">{{ path }}</code>
    </details>
    <textarea
      v-if="editing"
      ref="field"
      v-model="feedback"
      aria-label="拒绝原因"
      :placeholder="'拒绝时告诉 ' + provider + ' 下一步怎么做（选填）'"
      rows="2"
      :readonly="busy"
      maxlength="300"
    ></textarea>
    <div class="decision">
      <div class="deny-tools">
        <button
          class="text-btn deny"
          :disabled="busy"
          @click="decide($event, { allow: false, feedback: editing ? feedback.trim() : '' })"
        >
          <X />拒绝
        </button>
        <button
          class="icon feedback-trigger"
          title="填写拒绝原因"
          aria-label="填写拒绝原因"
          :aria-expanded="editing"
          :disabled="busy"
          @click="toggleFeedback"
        >
          <MessageSquarePlus />
        </button>
      </div>
      <button
        class="secondary"
        :aria-describedby="scopeId"
        :disabled="busy"
        @click="decide($event, { allow: true, allow_for_run: true })"
      >
        本次都允许
      </button>
      <button class="primary" :disabled="busy" @click="decide($event, { allow: true })">
        <Check />允许一次
      </button>
    </div>
  </div>
</template>
