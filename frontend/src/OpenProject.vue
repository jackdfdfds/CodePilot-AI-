<script setup lang="ts">
import { computed, ref } from 'vue'
import { ArrowUpRight, FolderOpen, Folder, LoaderCircle, ClipboardPaste, ArrowRight } from '@lucide/vue'
import GitMark from './GitMark.vue'
import type { Workspace } from './types'
import { request } from './useWorkbench'
import { missingText } from './present'
const emit = defineEmits<{ open: [space: Workspace]; working: [state: boolean] }>()
const kind = ref<'local' | 'github'>('local')
const local = ref('')
const repo = ref('')
const pending = ref<'browse' | 'open' | ''>('')
const error = ref('')
const isLocal = computed(() => kind.value === 'local')
const value = computed(() => (isLocal.value ? local.value : repo.value).trim())
function change(tab: 'local' | 'github') {
  kind.value = tab
  error.value = ''
}
function busy(state: 'browse' | 'open' | '') {
  pending.value = state
  emit('working', !!state)
}
async function browse() {
  if (pending.value) return
  error.value = ''
  busy('browse')
  try {
    const data = await request<{ path: string }>('workspaces/choose', {})
    if (data.path) {
      local.value = data.path
      busy('')
      await open()
    }
  } catch (e) {
    error.value = missingText(e)
  } finally {
    busy('')
  }
}
async function open() {
  if (pending.value) return
  if (!value.value && isLocal.value) {
    await browse()
    return
  }
  if (!value.value) return
  error.value = ''
  busy('open')
  try {
    const space = await request<Workspace>(isLocal.value ? 'workspaces' : 'workspaces/github', {
      path: value.value,
    })
    emit('open', space)
  } catch (e) {
    error.value = missingText(e)
  } finally {
    busy('')
  }
}
</script>
<template>
  <form class="open-project" @submit.prevent="open">
    <div class="source-tabs">
      <button type="button" :disabled="!!pending" :aria-pressed="isLocal" @click="change('local')">
        <Folder />本地文件夹
      </button>
      <button type="button" :disabled="!!pending" :aria-pressed="!isLocal" @click="change('github')">
        <GitMark />GitHub 仓库
      </button>
    </div>
    <div class="add-path">
      <div class="path-control" v-if="isLocal">
        <FolderOpen />
        <input
          autofocus
          v-model="local"
          aria-label="本地项目路径"
          placeholder="选择文件夹或粘贴绝对路径"
          autocomplete="off"
          :disabled="!!pending"
        />
        <button type="button" :disabled="!!pending" class="browse" @click="browse">浏览</button>
      </div>
      <div v-else class="path-control">
        <ClipboardPaste /><input
          v-model="repo"
          aria-label="GitHub 仓库地址"
          autocomplete="off"
          placeholder="https://github.com/owner/repo"
          :disabled="!!pending"
        />
      </div>
      <button type="submit" class="primary" :disabled="!!pending || (!isLocal && !value)">
        <LoaderCircle v-if="pending" class="spin" />{{
          pending === 'browse' ? '选择中' : pending ? '打开中' : isLocal ? '打开项目' : '导入仓库'
        }}<ArrowRight v-if="!pending && isLocal" /><ArrowUpRight v-else-if="!pending" />
      </button>
    </div>
    <p class="subtle">
      {{ isLocal ? '打开项目时只在本机扫描文件目录。' : '仅支持公开仓库，下载默认分支的文本快照。' }}
    </p>
    <p class="error" role="alert" v-if="error">{{ error }}</p>
  </form>
</template>
