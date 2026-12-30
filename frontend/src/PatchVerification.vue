<script setup lang="ts">
import { computed, ref } from 'vue'
import {
  ChevronDown,
  CircleAlert,
  CircleCheck,
  CircleX,
  FlaskConical,
  LoaderCircle,
  Play,
} from '@lucide/vue'
import type { Verification } from './types'

const props = defineProps<{
  result?: Verification | null
  stale: boolean
  pending: boolean
  locked: boolean
  scoped: boolean
}>()
const emit = defineEmits<{ verify: [] }>()
const open = ref(false)
const phase = computed(() => {
  if (props.stale) return 'stale'
  if (props.result?.status === 'passed' && !props.result.fixed) return 'unreproduced'
  if (props.result?.status === 'passed' && props.result.after?.acceptance === 0) return 'publicOnly'
  return props.result?.status || 'idle'
})
const label = {
  idle: '未运行测试',
  running: '验证中',
  passed: '测试通过',
  publicOnly: '仅公开测试通过',
  unreproduced: '未复现缺陷',
  failed: '测试失败',
  unverified: '未验证',
  stale: '结果已过期',
}
const icon = {
  idle: FlaskConical,
  running: LoaderCircle,
  passed: CircleCheck,
  publicOnly: CircleAlert,
  unreproduced: CircleAlert,
  failed: CircleX,
  unverified: CircleAlert,
  stale: CircleAlert,
}
const rows = computed(() => [
  { name: '修改前', data: props.result?.before },
  { name: '修改后', data: props.result?.after },
])
</script>

<template>
  <section class="verification" :data-phase="phase" aria-label="补丁验证">
    <button class="summary" :aria-expanded="open" @click="open = !open">
      <component :is="icon[phase]" :class="{ spin: phase === 'running' }" />
      <strong>{{ pending ? '验证补丁' : '验证记录' }}</strong>
      <span class="test-state" aria-live="polite">{{ label[phase] }}</span>
      <span class="grow" />
      <small v-if="result?.after && !stale">{{ result.after.passed }} / {{ result.after.total }}</small>
      <ChevronDown class="chevron" />
    </button>
    <div v-if="open" class="details">
      <template v-if="result">
        <p class="verdict" role="status">
          <template v-if="stale">本地文件已变化，以下结果只适用于上次验证的副本。</template>
          <template v-else-if="phase === 'publicOnly'">本次没有运行独立验收，仍可能遗漏边界情况。</template>
          <template v-else>{{ result.message }}</template>
        </p>
        <p v-if="phase === 'publicOnly' && pending">
          <template v-if="scoped">验证仅覆盖所选范围。独立验收用例也需包含在授权范围内。</template>
          <template v-else>可在项目的 acceptance/ 目录放入独立测试，再点“重新验证”。</template>
        </p>
        <table v-if="result.before" aria-label="测试结果对比">
          <thead>
            <tr>
              <th>版本</th>
              <th>通过 / 总计</th>
              <th>失败</th>
              <th>跳过</th>
              <th>独立验收</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in rows" :key="row.name">
              <th>{{ row.name }}</th>
              <template v-if="row.data">
                <td>{{ row.data.passed }} / {{ row.data.total }}</td>
                <td :class="{ bad: row.data.failed }">{{ row.data.failed }}</td>
                <td>{{ row.data.skipped }}</td>
                <td>
                  {{
                    row.data.acceptance ? row.data.acceptance_passed + ' / ' + row.data.acceptance : '无'
                  }}
                </td>
              </template>
              <td v-else colspan="4">{{ phase === 'running' ? '执行中…' : '无结果' }}</td>
            </tr>
          </tbody>
        </table>
        <p v-if="result.after && (result.fixed || result.regressions)" class="delta">
          修复 {{ result.fixed }} 项 · 回退 {{ result.regressions }} 项
        </p>
        <ul v-if="result.failures.length" aria-label="修改后失败用例">
          <li v-for="failure in result.failures" :key="failure">{{ failure }}</li>
          <li v-if="(result.after?.failed || 0) > result.failures.length">仅显示前 5 项</li>
        </ul>
        <p v-if="result.frozen_changes">已排除补丁中 {{ result.frozen_changes }} 个测试文件的改动。</p>
        <p v-if="phase !== 'running'" class="meta" :title="result.image">
          {{ new Date(result.started_at).toLocaleString() }} ·
          {{ (result.elapsed_ms / 1000).toFixed(1) }} 秒
          <span v-if="result.snapshot"> · 快照 {{ result.snapshot.slice(0, 8) }}</span>
        </p>
      </template>
      <div v-if="pending && phase !== 'running'" class="confirm">
        <p>
          本机 Docker 只运行{{ scoped ? '所选范围' : '项目可用范围' }}内的 .py 文件。两份副本共用原版
          unittest 用例，含范围内的 acceptance/ 独立验收。
        </p>
        <div class="run">
          <span>断网 · 每组 20 秒 · 不写回</span>
          <button class="secondary" :disabled="locked" @click="$event.detail < 2 && emit('verify')">
            <Play />{{ result ? '重新验证' : '开始验证' }}
          </button>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.verification {
  --phase-color: var(--accent-ink);
  border-top: 1px solid var(--rule);
  background: var(--surface);
  flex: none;
  color: var(--sub);
  font-size: 12px;
}
.verification[data-phase='failed'] {
  --phase-color: var(--red);
}
.verification:is(
  [data-phase='unverified'],
  [data-phase='stale'],
  [data-phase='unreproduced'],
  [data-phase='publicOnly']
) {
  --phase-color: var(--amber);
}
.summary {
  display: flex;
  align-items: center;
  width: 100%;
  padding: 9px 16px;
  gap: 8px;
  color: var(--phase-color);
  min-height: 39px;
}
.summary:hover {
  background: var(--tint);
}
.summary strong {
  font-size: 13px;
  font-weight: 560;
}
.summary svg,
.run svg {
  width: 15px;
  height: 15px;
}
.summary .test-state,
.summary small {
  color: inherit;
  font-size: 12px;
}
[data-phase='idle'] .summary .test-state,
.chevron {
  color: var(--muted);
}
.summary[aria-expanded='true'] .chevron {
  transform: rotate(180deg);
}
.details {
  max-height: min(42dvh, 330px);
  overflow: auto;
  padding: 0 16px 12px;
  overflow-wrap: anywhere;
}
.details p {
  margin: 0;
  line-height: 1.65;
}
.verdict {
  color: var(--phase-color);
  font-weight: 520;
}
.details table {
  width: 100%;
  border-spacing: 0;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  margin: 6px 0;
}
.details td,
.details th {
  text-align: right;
  padding: 4px 3px;
  border-bottom: 1px solid var(--rule);
  font-weight: 450;
}
.details th:first-child {
  text-align: left;
}
.details td {
  color: var(--ink);
}
.details .bad,
.details ul {
  color: var(--red);
}
.details ul {
  padding: 0;
  list-style: none;
  font: 11.5px/1.6 var(--mono);
  margin: 6px 0;
}
.details .meta {
  color: var(--muted);
  font-size: 11px;
  margin-top: 4px;
}
.details .delta {
  color: var(--ink);
}
.meta + .confirm {
  border-top: 1px solid var(--rule);
  margin-top: 8px;
  padding-top: 8px;
}
.run {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  margin-top: 8px;
  flex-wrap: wrap;
}
.run .secondary {
  padding: 5px 10px;
  min-height: 30px;
  font-size: 12px;
  color: var(--accent-ink);
  background: var(--accent-tint);
  border: 0;
}
.run .secondary:hover {
  background: var(--accent-hover-tint);
}
@container review (max-width: 390px) {
  .summary,
  .details {
    padding-inline: 10px;
  }
  .details table,
  .run span {
    font-size: 11px;
  }
}
</style>
