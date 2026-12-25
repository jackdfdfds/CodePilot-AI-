<script setup lang="ts">
import { computed } from 'vue'
import {
  Folder,
  Braces,
  FileCode2,
  FileText,
  FileType,
  Database,
  FileCog,
  FileSpreadsheet,
  Terminal,
} from '@lucide/vue'
const props = defineProps<{ path: string }>()
const badge = computed(() => {
  if (props.path.endsWith('/')) return { icon: Folder, tone: 'blue' }
  const ext = props.path.toLowerCase().split('.').pop() || ''
  if (['md', 'rst', 'txt', 'markdown'].includes(ext)) return { icon: FileText, tone: 'blue' }
  if (['json', 'jsonc'].includes(ext)) return { icon: Braces, tone: 'amber' }
  if (['sql', 'prisma'].includes(ext)) return { icon: Database, tone: 'blue' }
  if (['yaml', 'yml', 'ini', 'toml', 'xml', 'lock', 'conf'].includes(ext))
    return { icon: FileCog, tone: 'slate' }
  if (['ts', 'tsx', 'py', 'pyi'].includes(ext)) return { icon: FileCode2, tone: 'blue' }
  if (['js', 'jsx', 'java', 'html', 'rs'].includes(ext)) return { icon: FileCode2, tone: 'amber' }
  if (['css', 'scss', 'less'].includes(ext)) return { icon: FileType, tone: 'purple' }
  if (['sh', 'cmd', 'bat', 'ps1'].includes(ext)) return { icon: Terminal, tone: 'slate' }
  if (['csv', 'tsv'].includes(ext)) return { icon: FileSpreadsheet, tone: 'teal' }
  return { icon: FileCode2, tone: 'teal' }
})
</script>
<template>
  <span class="file-icon" :data-tone="badge.tone"><component :is="badge.icon" /></span>
</template>
