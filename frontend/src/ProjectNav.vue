<script setup lang="ts">
import { ref, computed } from 'vue'
import {
  Check,
  ChevronDown,
  Copy,
  Folder,
  FolderOpen,
  GitPullRequest,
  History,
  LoaderCircle,
  MessageSquare,
  Moon,
  PanelLeft,
  Plus,
  Search,
  Settings,
  SquarePen,
  Sun,
  Trash2,
  CircleAlert,
  CircleDashed,
  CirclePause,
} from '@lucide/vue'
import { date, isActive, patchStatus, statusText } from './present'
import type { RunHead, Workspace } from './types'
import GitMark from './GitMark.vue'
import CodePilotBrand from './CodePilotBrand.vue'
const props = defineProps<{
  spaces: Workspace[]
  workspace?: Workspace
  recent: RunHead[]
  activeId?: string
  busy: boolean
  online: boolean
  dark: boolean
  threadTitle: (r: RunHead) => string
}>()
const emit = defineEmits<{
  close: []
  fresh: []
  search: []
  settings: []
  theme: []
  projects: []
  pick: [project: Workspace]
  open: [id: string]
  remove: [head: RunHead]
}>()
const copyStatus = ref('')
const otherProjects = computed(() => props.spaces.filter((w) => w.id !== props.workspace?.id))
const openList = ref(false)
const shortTime = (value: string | null) => {
  if (!value) return ''
  const d = new Date(value)
  if (d.toDateString() === new Date().toDateString())
    return d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })
  return d.toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric' })
}
async function copyPath() {
  if (!props.workspace) return
  try {
    await navigator.clipboard.writeText(props.workspace.path)
    copyStatus.value = '已复制'
  } catch {
    copyStatus.value = '复制失败'
  }
  setTimeout(() => (copyStatus.value = ''), 1500)
}
</script>
<template>
  <aside class="sidebar" aria-label="导航栏">
    <div class="brand">
      <CodePilotBrand />
      <button class="icon" aria-label="收起侧栏" title="收起侧栏 · Ctrl B" @click="emit('close')">
        <PanelLeft />
      </button>
    </div>
    <nav class="shortcuts">
      <button class="nav-btn new-chat" :disabled="busy" @click="emit('fresh')" aria-label="新建对话">
        <SquarePen />新建对话<kbd>Ctrl K</kbd>
      </button>
      <button class="nav-btn search-chats" @click="emit('search')" aria-label="搜索对话">
        <Search />搜索对话<kbd>Ctrl P</kbd>
      </button>
    </nav>
    <section class="projects-nav">
      <div class="nav-label">
        工作区
        <button
          class="icon"
          title="打开其他项目"
          aria-label="添加项目"
          :disabled="!online"
          @click="emit('projects')"
        >
          <Plus />
        </button>
      </div>
      <div v-if="workspace" class="project-list">
        <div class="project-row">
          <button
            class="nav-btn selected"
            :disabled="!online"
            aria-label="切换项目"
            @click="emit('projects')"
            :title="workspace.path"
          >
            <GitMark v-if="workspace.kind === 'github'" /><FolderOpen v-else /><span class="project-name">{{
              workspace.name
            }}</span
            ><ChevronDown />
          </button>
          <button
            class="icon copy-path"
            :title="copyStatus || '复制项目路径'"
            aria-label="复制项目路径"
            @click="copyPath"
          >
            <Check v-if="copyStatus === '已复制'" /><Copy v-else />
          </button>
        </div>
        <button
          class="more-projects"
          v-if="otherProjects.length"
          :aria-expanded="openList"
          @click="openList = !openList"
        >
          <ChevronDown :class="{ folded: !openList }" />其他项目<span>{{ otherProjects.length }}</span>
        </button>
        <div class="other-projects" v-if="openList">
          <button
            v-for="w in otherProjects"
            :key="w.id"
            :title="w.path"
            class="nav-btn"
            @click="emit('pick', w)"
          >
            <GitMark v-if="w.kind === 'github'" /><Folder v-else /><span class="project-name">{{
              w.name
            }}</span>
          </button>
        </div>
      </div>
      <button v-else class="nav-btn" @click="emit('projects')" aria-label="切换项目">
        <Folder />打开项目
      </button>
    </section>
    <section class="history-nav">
      <div class="nav-label">
        最近对话
        <button class="icon" title="全部对话" aria-label="全部对话" @click="emit('search')">
          <History />
        </button>
      </div>
      <nav class="chat-list" aria-label="最近对话">
        <div v-for="h in recent" :key="h.id" class="chat-row" :class="{ removable: !isActive(h) }">
          <button
            class="nav-btn"
            :aria-current="activeId === h.id ? 'page' : undefined"
            :title="
              [
                threadTitle(h),
                date(h.created_at),
                h.patch ? patchStatus[h.patch.status] : statusText[h.status],
              ].join(' · ')
            "
            @click="emit('open', h.id)"
          >
            <LoaderCircle v-if="h.status === 'running'" class="spin" />
            <CirclePause v-else-if="h.status === 'waiting'" class="pending" />
            <CircleAlert v-else-if="h.status === 'failed'" class="failed" />
            <CircleDashed v-else-if="h.status === 'incomplete' || h.status === 'cancelled'" />
            <GitPullRequest v-else-if="h.patch" :class="{ pending: h.patch.status === 'pending' }" />
            <MessageSquare v-else />
            <span class="thread-name">{{ threadTitle(h) }}</span>
            <time v-if="h.created_at" :datetime="h.created_at">{{ shortTime(h.created_at) }}</time>
            <span class="sr-only">{{ h.patch ? patchStatus[h.patch.status] : statusText[h.status] }}</span>
          </button>
          <button
            v-if="!isActive(h)"
            class="remove-chat icon"
            :disabled="busy || !online"
            title="删除对话"
            :aria-label="'删除对话 ' + threadTitle(h)"
            @click="$event.detail < 2 && emit('remove', h)"
          >
            <Trash2 />
          </button>
        </div>
        <p v-if="!recent.length" class="empty-history">暂无对话</p>
      </nav>
    </section>
    <slot />
    <footer class="rail-footer">
      <button class="nav-btn" @click="emit('settings')"><Settings />设置</button>
      <button
        class="icon theme-switch"
        :aria-label="dark ? '切换浅色' : '切换深色'"
        :title="dark ? '切换浅色' : '切换深色'"
        @click="emit('theme')"
      >
        <Sun v-if="dark" /><Moon v-else />
      </button>
    </footer>
  </aside>
</template>
