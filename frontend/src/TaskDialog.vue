<script setup lang="ts">
import { ref, computed } from 'vue'
import { ElDialog } from 'element-plus/es/components/dialog/index'
import { ArrowUp, ShieldCheck, Folder, Settings2, LoaderCircle } from '@lucide/vue'
import type { NewTask, Workspace } from './types'
import { strategies } from './present'
import FileIcon from './FileIcon.vue'
const props = defineProps<{
  task: NewTask
  space: Workspace
  online: boolean
  busy: boolean
  error: string
  outputLimit: number
}>()
const emit = defineEmits<{ close: []; submit: [task: NewTask]; settings: [] }>()
const allow = ref(false)
const selected = computed(() => props.task.selected_files)
function send() {
  if (!props.online || props.busy) return
  emit('submit', { ...props.task, consent: true, allow_selected: allow.value && !!selected.value.length })
}
</script>
<template>
  <ElDialog
    title="发送到 DeepSeek"
    :model-value="true"
    width="508px"
    align-center
    :close-on-click-modal="!busy"
    :close-on-press-escape="!busy"
    :show-close="!busy"
    @close="emit('close')"
  >
    <div class="send-project">
      <Folder />{{ space.name }}
      <span>{{ selected.length ? '已限定 ' + selected.length + ' 个文件' : '整个项目 · 只读' }}</span>
    </div>
    <div class="send-question">{{ task.goal }}</div>
    <div class="scope-list" v-if="selected.length">
      <div v-for="f in selected" :key="f"><FileIcon :path="f" />{{ f }}</div>
    </div>
    <label class="permission" v-if="selected.length">
      <input type="checkbox" v-model="allow" :disabled="busy" />
      <span>本次允许直接读取所选文件<small>仅限本次问题。后续追问需要重新授权。</small></span>
    </label>
    <p v-if="!allow" class="fine-print"><ShieldCheck />每次查看目录、搜索或读取文件前都需要你确认。</p>
    <button class="budget-link" :disabled="busy" @click="emit('settings')">
      <Settings2 />{{ strategies[task.context.strategy] }} · 最多 {{ task.max_calls }} 次请求（含摘要）
    </button>
    <p class="fine-print">
      本次按量计费。将发送问题、工具说明{{
        task.parent_id ? '、上一轮问题与回答（回答最多保留末尾 8,000 字）' : ''
      }}{{ allow ? '、所选文件名和范围内的工具结果' : '、确认后的结果和拒绝反馈' }}。单次回答上限
      {{ outputLimit.toLocaleString('en-US') }} Token。
    </p>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <template #footer
      ><button class="secondary" :disabled="busy" @click="emit('close')">取消</button
      ><button class="primary" :disabled="busy || !online" @click="send">
        <LoaderCircle v-if="busy" class="spin" /><ArrowUp v-else />{{ busy ? '发送中' : '确认发送' }}
      </button></template
    >
  </ElDialog>
</template>
