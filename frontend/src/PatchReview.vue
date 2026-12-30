<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  Check,
  ChevronRight,
  CircleDashed,
  Columns2,
  FileDiff,
  GitPullRequest,
  LoaderCircle,
  Maximize2,
  Minimize2,
  RefreshCw,
  Rows2,
  Undo2,
  WrapText,
  X,
} from '@lucide/vue'
import FileIcon from './FileIcon.vue'
import MonacoSurface from './MonacoSurface.vue'
import PatchVerification from './PatchVerification.vue'
import { patchStatus } from './present'
import type { PatchAction, PatchDetail, PatchFile, Run } from './types'
import { request } from './useWorkbench'

const props = defineProps<{ run: Run; expanded: boolean; blocked: boolean }>()
const emit = defineEmits<{ updated: [run: Run]; close: []; expand: [] }>()
const pane = ref<HTMLElement>()
const surface = ref<InstanceType<typeof MonacoSurface>>()
const detail = shallowRef<PatchDetail>()
const path = ref('')
const showLocal = ref(false)
const comparison = ref(0)
const changes = ref(0)
const loading = ref(false)
const saving = ref<PatchAction>()
const requesting = ref(false)
const verifying = computed(() => requesting.value || props.run.verification?.status === 'running')
const error = ref('')
const wrap = ref(true)
const wide = ref(false)
const splitPreference = ref<boolean>()
const split = computed(() => splitPreference.value ?? wide.value)
const file = computed(() => detail.value?.files.find((f) => f.path === path.value))
const conflictFiles = computed(() => detail.value?.files.filter((f) => f.conflict) || [])
const deleted = computed(() => detail.value?.files.filter((f) => f.kind === 'deleted').length || 0)
const status = computed(() => props.run.patch!.status)
const applied = computed(() => status.value === 'applied')
const pending = computed(() => status.value === 'pending')
const warning = computed(() => {
  if (!pending.value || !detail.value) return ''
  const risks = new Set(detail.value.files.flatMap((f) => f.risks))
  risks.delete('将删除文件')
  return [...(deleted.value ? ['本次将删除 ' + deleted.value + ' 个文件'] : []), ...risks].join(' · ')
})
const locked = computed(
  () =>
    props.blocked ||
    verifying.value ||
    loading.value ||
    !!saving.value ||
    detail.value?.revision !== props.run.revision,
)
const localAvailable = computed(() => file.value?.conflict?.current !== undefined)
const before = computed(() => (showLocal.value ? file.value?.conflict?.current : file.value?.before))
const after = computed(() => (showLocal.value && applied.value ? file.value?.before : file.value?.after))
// Monaco normalizes line endings. Keep format-only changes visible during conflict review.
function sourceFormat(text: string) {
  const lineEndings = new Set(text.match(/\r\n|\r|\n/g))
  const eol =
    lineEndings.size > 1
      ? '混合换行'
      : lineEndings.has('\r\n')
        ? 'CRLF'
        : lineEndings.has('\r')
          ? 'CR'
          : lineEndings.has('\n')
            ? 'LF'
            : '无换行'
  return (text.startsWith('\ufeff') ? 'UTF-8 BOM' : 'UTF-8') + ' · ' + eol
}
const formats = computed(() => {
  if (typeof before.value !== 'string' || typeof after.value !== 'string') return ''
  const from = sourceFormat(before.value),
    to = sourceFormat(after.value)
  return from === to ? '' : from + ' → ' + to
})
const kinds = { modified: '修改', added: '新增', deleted: '删除' }
const endpoint = 'runs/' + props.run.id
let observer: ResizeObserver | undefined
let ticket = 0
let disposed = false

function select(f: PatchFile) {
  if (path.value === f.path) return
  path.value = f.path
  showLocal.value = false
}
function message(e: unknown) {
  return e instanceof Error ? e.message : '操作未完成，请重试。'
}
async function compare(keepError = false) {
  if (saving.value) return
  const id = ++ticket
  loading.value = true
  if (!keepError) error.value = ''
  try {
    const result = await request<PatchDetail>(endpoint + '/patch')
    if (id !== ticket) return
    if (result.revision !== props.run.revision) {
      // A different tab may have made a decision since we last saw this task.
      const run = await request<Run>(endpoint)
      if (id !== ticket) return
      emit('updated', run)
      return
    }
    // Change the diff model only after the new disk snapshot arrives.
    if (showLocal.value) comparison.value++
    detail.value = result
    const firstConflict = conflictFiles.value[0]
    if (!file.value || (firstConflict && !file.value.conflict)) select(firstConflict || result.files[0])
    if (!localAvailable.value) showLocal.value = false
  } catch (e) {
    if (id === ticket) {
      detail.value = undefined
      error.value = message(e)
    }
  } finally {
    if (id === ticket) loading.value = false
  }
}
async function verify() {
  if (!pending.value || locked.value || !detail.value?.can_verify || conflictFiles.value.length) return
  requesting.value = true
  error.value = ''
  try {
    const run = await request<Run>(endpoint + '/patch/verify', {
      revision: detail.value.revision,
      consent: true,
    })
    if (!disposed) emit('updated', run)
  } catch (e) {
    if (!disposed) {
      error.value = message(e)
      await compare(true)
    }
  } finally {
    requesting.value = false
  }
}
async function decide(action: PatchAction) {
  if (locked.value || !detail.value || (action !== 'discard' && conflictFiles.value.length)) return
  saving.value = action
  error.value = ''
  try {
    const updated = await request<Run>(endpoint + '/patch', { action, revision: detail.value.revision })
    if (!disposed) {
      emit('updated', updated)
      await nextTick()
    }
  } catch (e) {
    if (!disposed) error.value = message(e)
  } finally {
    saving.value = undefined
    // A WebSocket event can reach the parent before this POST returns.
    if (!disposed && (error.value || props.run.revision !== detail.value?.revision))
      await compare(!!error.value)
  }
}
watch(
  () => props.run.revision,
  () => {
    void compare()
  },
  { immediate: true },
)
watch([path, showLocal, comparison], () => {
  changes.value = 0
})
onMounted(() => {
  observer = new ResizeObserver(([entry]) => {
    wide.value = entry.contentRect.width >= 830
  })
  if (pane.value) observer.observe(pane.value)
})
onBeforeUnmount(() => {
  disposed = true
  ticket++
  observer?.disconnect()
})
</script>

<template>
  <aside ref="pane" class="files-pane patch-pane" :class="{ expanded }" tabindex="-1" aria-label="修改审查">
    <header class="pane-header">
      <GitPullRequest class="patch-mark" />
      <h2>审查修改</h2>
      <span class="patch-status" :data-status="status" role="status">{{ patchStatus[status] }}</span>
      <span class="grow" />
      <button
        v-if="!conflictFiles.length && (pending || applied || error)"
        class="icon"
        aria-label="重新比较"
        title="重新比较本地文件"
        :disabled="loading || !!saving"
        @click="compare()"
      >
        <RefreshCw :class="{ spin: loading }" />
      </button>
      <button
        class="icon expand"
        :title="expanded ? '收起面板' : '放大面板'"
        :aria-label="expanded ? '收起面板' : '放大面板'"
        @click="emit('expand')"
      >
        <Minimize2 v-if="expanded" /><Maximize2 v-else />
      </button>
      <button class="icon" aria-label="关闭修改审查" title="关闭修改审查" @click="emit('close')">
        <X />
      </button>
    </header>
    <div v-if="error && !conflictFiles.length" role="alert" class="alert">{{ error }}</div>
    <div v-if="!detail && loading" class="empty"><LoaderCircle class="spin" />正在读取修改…</div>
    <template v-if="detail && file">
      <nav class="patch-files" aria-label="变更文件">
        <button
          v-for="f in detail.files"
          :key="f.path"
          :aria-pressed="file === f"
          :title="f.path"
          @click="select(f)"
        >
          <FileIcon :path="f.path" />
          <span class="patch-path" dir="auto">{{ f.path }}</span>
          <AlertTriangle v-if="f.conflict" class="patch-warning" :aria-label="f.conflict.reason" />
          <span class="patch-kind" :data-kind="f.kind">{{
            f.kind === 'modified' && f.conflict ? '冲突' : kinds[f.kind]
          }}</span>
          <span class="plus-count">+{{ f.additions }}</span>
          <span class="minus-count">−{{ f.deletions }}</span>
        </button>
      </nav>
      <div v-if="conflictFiles.length" class="patch-conflicts" role="alert">
        <AlertTriangle />
        <div>
          <strong>{{ conflictFiles.length }} 个文件有冲突，已暂停{{ applied ? '撤销' : '应用' }}</strong>
          <p v-if="error">{{ error }}</p>
          <p v-else-if="file.conflict">
            {{ file.conflict.reason.replace(/。$/, '') }}。请先核对本地改动，再重新比较。
          </p>
          <button v-else class="conflict-link" @click="select(conflictFiles[0])">
            查看冲突文件<ChevronRight />
          </button>
        </div>
        <button class="secondary" :disabled="loading || !!saving" @click="compare()">重新比较</button>
      </div>
      <div v-else-if="warning" class="patch-caution">
        <AlertTriangle />
        {{ warning }}
      </div>
      <div class="patch-toolbar">
        <div v-if="localAvailable" class="reader-tabs" role="group" aria-label="对比内容">
          <button :aria-pressed="!showLocal" @click="showLocal = false">原补丁</button>
          <button :aria-pressed="showLocal" @click="showLocal = true">对比本地</button>
        </div>
        <span v-else class="change-count"
          ><FileDiff />{{ changes ? changes + ' 处改动' : '文件对比' }}</span
        >
        <div class="grow" />
        <template v-if="changes > 1">
          <button
            class="icon"
            aria-label="上一处改动"
            title="上一处改动"
            @click="surface?.move('previous')"
          >
            <ArrowUp />
          </button>
          <button class="icon" aria-label="下一处改动" title="下一处改动" @click="surface?.move('next')">
            <ArrowDown />
          </button>
        </template>
        <button
          class="icon"
          :aria-pressed="wrap"
          aria-label="自动换行"
          title="自动换行"
          @click="wrap = !wrap"
        >
          <WrapText />
        </button>
        <button
          class="icon"
          :aria-label="split ? '切换行内对比' : '切换并排对比'"
          :title="split ? '切换行内对比' : '切换并排对比'"
          @click="splitPreference = !split"
        >
          <Rows2 v-if="split" /><Columns2 v-else />
        </button>
      </div>
      <div v-if="split || showLocal" class="diff-labels" :class="{ inline: !split }">
        <span>{{ showLocal ? '当前本地' : '修改前' }}{{ before === null ? ' · 不存在' : '' }}</span>
        <span
          >{{ showLocal && applied ? '撤销目标' : '修改后' }}{{ after === null ? ' · 不存在' : '' }}</span
        >
      </div>
      <div v-if="formats" class="patch-format">{{ formats }}</div>
      <div v-if="!before && !after" class="empty">
        {{ before === after ? '内容相同' : after === null ? '删除空文件' : '新增空文件' }}
      </div>
      <MonacoSurface
        v-else
        ref="surface"
        :key="file.path + ':' + showLocal + ':' + comparison"
        :filename="file.path"
        :original="before ?? ''"
        :text="after ?? ''"
        :wrap="wrap"
        :split="split"
        @ready="changes = $event"
      />
      <PatchVerification
        v-if="detail.can_verify && (pending || run.verification)"
        :result="run.verification"
        :stale="!!detail.verification_stale"
        :pending="pending"
        :locked="locked || !!conflictFiles.length"
        :scoped="!!run.selected_files.length"
        @verify="verify"
      />
      <footer class="patch-actions">
        <span
          v-if="!detail.can_verify || (!pending && !run.verification)"
          class="test-state"
          title="未运行测试"
          ><CircleDashed />未运行测试</span
        >
        <span class="grow" />
        <template v-if="pending">
          <button
            class="secondary discard-patch"
            :disabled="locked"
            @click="$event.detail < 2 && decide('discard')"
          >
            <LoaderCircle v-if="saving === 'discard'" class="spin" />丢弃
          </button>
          <button
            class="primary"
            aria-label="应用修改"
            :title="'将全部 ' + detail.files.length + ' 个文件的修改应用到本地项目'"
            :disabled="locked || !!conflictFiles.length"
            @click="$event.detail < 2 && decide('apply')"
          >
            <LoaderCircle v-if="saving === 'apply'" class="spin" /><Check v-else />应用修改<span
              v-if="detail.files.length > 1"
              class="batch-count"
              >{{ detail.files.length }}</span
            >
          </button>
        </template>
        <button
          v-else-if="applied"
          class="secondary"
          :disabled="locked || !!conflictFiles.length"
          @click="$event.detail < 2 && decide('revert')"
        >
          <LoaderCircle v-if="saving === 'revert'" class="spin" /><Undo2 v-else />撤销修改
        </button>
        <small v-else>保留修改记录</small>
      </footer>
    </template>
  </aside>
</template>
