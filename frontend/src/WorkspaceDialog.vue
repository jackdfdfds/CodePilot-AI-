<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElDialog } from 'element-plus/es/components/dialog/index'
import {
  Check,
  ChevronRight,
  Folder,
  FolderOpen,
  FolderPlus,
  GitBranch,
  HardDrive,
  ShieldCheck,
} from '@lucide/vue'
import type { Workspace } from './types'
import { request } from './useWorkbench'

const props = defineProps<{ current: Workspace; spaces: Workspace[] }>()
const emit = defineEmits<{ close: []; select: [space: Workspace] }>()
const all = ref(props.spaces)
const form = ref<'local' | 'github'>('local')
const local = ref('')
const github = ref('')
const error = ref('')
const pending = ref<'picker' | 'open' | ''>('')
const isLocal = computed(() => form.value === 'local')
const value = computed(() => (isLocal.value ? local.value : github.value).trim())
onMounted(async () => {
  try {
    all.value = await request<Workspace[]>('workspaces')
  } catch {
    error.value = '无法刷新工作区，请确认本地服务在线。'
  }
})
async function pick() {
  pending.value = 'picker'
  error.value = ''
  try {
    const result = await request<{ path: string }>('workspaces/choose', {})
    if (result.path) local.value = result.path
  } catch (e) {
    error.value = e instanceof Error ? e.message : '请手动填写项目路径。'
  } finally {
    pending.value = ''
  }
}
async function add() {
  if (pending.value || !value.value) return
  pending.value = 'open'
  error.value = ''
  try {
    const space = await request<Workspace>(isLocal.value ? 'workspaces' : 'workspaces/github', {
      path: value.value,
    })
    emit('select', space)
  } catch (e) {
    error.value = e instanceof Error ? e.message : '工作区无法打开。'
  } finally {
    pending.value = ''
  }
}
</script>
<template>
  <ElDialog
    :model-value="true"
    title="切换工作区"
    width="566px"
    align-center
    :close-on-click-modal="!pending"
    :close-on-press-escape="!pending"
    :show-close="!pending"
    @close="emit('close')"
  >
    <div class="space-list">
      <button
        v-for="space in all"
        :key="space.id"
        :disabled="!!pending"
        type="button"
        :aria-current="space.id === current.id ? 'true' : undefined"
        @click="emit('select', space)"
      >
        <span class="space-symbol"><GitBranch v-if="space.kind === 'github'" /><Folder v-else /></span>
        <span
          ><strong>{{ space.name }} <small v-if="space.kind === 'practice'">内置练习</small></strong>
          <code :title="space.path">{{ space.path }}</code></span
        >
        <Check v-if="space.id === current.id" /><ChevronRight v-else />
      </button>
    </div>
    <form id="open-project" class="open-project" @submit.prevent="add">
      <div class="space-options">
        <button
          type="button"
          :aria-pressed="isLocal"
          :disabled="!!pending"
          @click="((form = 'local'), (error = ''))"
        >
          <HardDrive />本地文件夹
        </button>
        <button
          type="button"
          :aria-pressed="!isLocal"
          :disabled="!!pending"
          @click="((form = 'github'), (error = ''))"
        >
          <GitBranch />GitHub 仓库
        </button>
      </div>
      <div class="path-entry" v-if="isLocal">
        <input
          aria-label="本地项目路径"
          v-model="local"
          :disabled="!!pending"
          placeholder="粘贴本机项目的绝对路径"
          autocomplete="off"
        />
        <button type="button" class="secondary" :disabled="!!pending" @click="pick">
          <FolderOpen />{{ pending === 'picker' ? '选择中…' : '浏览' }}
        </button>
      </div>
      <div v-else class="path-entry">
        <input
          aria-label="GitHub 仓库地址"
          v-model="github"
          :disabled="!!pending"
          placeholder="https://github.com/owner/repo"
          autocomplete="off"
        />
      </div>
      <p class="safety">
        <ShieldCheck />{{
          isLocal
            ? '仅在本机列出可用源码。选择工作区不会将代码发送给模型。'
            : '从 GitHub 下载公开仓库的文本快照，压缩包上限 12 MB。导入时不运行代码，不使用密钥。'
        }}
      </p>
      <p v-if="error" class="error-text" role="alert">{{ error }}</p>
    </form>
    <template #footer>
      <button type="button" class="secondary" :disabled="!!pending" @click="emit('close')">取消</button>
      <button type="submit" form="open-project" class="primary" :disabled="!value || !!pending">
        <FolderPlus />{{ pending === 'open' ? '正在打开…' : isLocal ? '打开工作区' : '导入公开仓库' }}
      </button>
    </template>
  </ElDialog>
</template>
