<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { ElDialog } from 'element-plus/es/components/dialog/index'
import { Folder, Check } from '@lucide/vue'
import { request } from './useWorkbench'
import GitMark from './GitMark.vue'
import OpenProject from './OpenProject.vue'
import type { Workspace } from './types'
const props = defineProps<{ spaces: Workspace[]; current?: Workspace }>()
const emit = defineEmits<{ select: [space: Workspace]; close: [] }>()
const all = ref(props.spaces)
const pending = ref(false)
onMounted(async () => {
  all.value = await request<Workspace[]>('workspaces').catch(() => props.spaces)
})
</script>
<template>
  <ElDialog
    title="打开项目"
    width="590px"
    align-center
    :model-value="true"
    :close-on-click-modal="!pending"
    :close-on-press-escape="!pending"
    :show-close="!pending"
    @close="emit('close')"
  >
    <OpenProject @open="(space) => emit('select', space)" @working="(state) => (pending = state)" />
    <template v-if="all.length">
      <h3 class="list-heading">最近项目</h3>
      <div class="space-list">
        <button
          v-for="w in all"
          :key="w.id"
          :disabled="pending"
          :aria-current="current?.id === w.id ? 'true' : undefined"
          @click="emit('select', w)"
        >
          <GitMark v-if="w.kind === 'github'" /><Folder v-else />
          <span
            ><strong>{{ w.name }}</strong
            ><small :title="w.path">{{ w.path }}</small></span
          >
          <Check v-if="current?.id === w.id" />
        </button>
      </div>
    </template>
  </ElDialog>
</template>
