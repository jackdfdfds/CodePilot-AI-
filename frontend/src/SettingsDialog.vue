<script setup lang="ts">
import { ref, computed, nextTick } from 'vue'
import { ElDialog } from 'element-plus/es/components/dialog/index'
import { ArrowLeft, Boxes, Check, ChevronDown, ChevronRight, Plus, SlidersHorizontal, X } from '@lucide/vue'
import type { Setup, Policy, ModelCatalog, ModelChoice, Provider } from './types'
import { modelLabel } from './present'
import ProviderMark from './ProviderMark.vue'
import ProviderDetail from './ProviderDetail.vue'
import AgentPreferences from './AgentPreferences.vue'

const props = defineProps<{
  setup: Setup
  policy: Policy
  limit: number
  online: boolean
  locked: boolean
  choice?: ModelChoice
  defaultModel?: ModelChoice
  initialPage: 'models' | 'advanced'
  editProvider: string
  hasProject: boolean
}>()
const emit = defineEmits<{
  close: []
  save: [policy: Policy, limit: number]
  default: [choice: ModelChoice]
  catalog: [catalog: ModelCatalog]
  pick: [choice: ModelChoice]
}>()
const page = ref(props.initialPage)
const busy = ref(false)
const selected = ref(props.editProvider)
const editing = ref(!!props.editProvider)
const pane = ref<HTMLElement>()
const detail = computed(() => props.setup.providers.find((p) => p.id === selected.value))
const services = computed(() => props.setup.providers.filter((p) => p.configured))
const defaultAvailable = computed(() => services.value.some((p) => p.id === props.defaultModel?.provider))
function go(next: 'models' | 'advanced', p?: Provider) {
  if (busy.value) return
  const last = selected.value
  editing.value = false
  selected.value = p?.id || ''
  page.value = next
  nextTick(() => {
    if (!pane.value) return
    pane.value.scrollTop = 0
    if (!p && last)
      pane.value
        .querySelector<HTMLButtonElement>('[data-service="' + last + '"]')
        ?.focus({ preventScroll: true })
    else if (p)
      pane.value.querySelector<HTMLButtonElement>('.settings-back')?.focus({ preventScroll: true })
  })
}
function changeDefault(e: Event) {
  const model = (e.target as HTMLSelectElement).value
  const provider = services.value.find((p) => p.models.some((m) => m.id === model))
  if (provider) emit('default', { provider: provider.id, model })
}
function removed(updated: ModelCatalog) {
  emit('catalog', updated)
  busy.value = false
  go('models')
}
</script>
<template>
  <ElDialog
    title="设置"
    class="model-settings"
    width="762px"
    align-center
    :model-value="true"
    :show-close="false"
    :close-on-click-modal="!busy"
    :close-on-press-escape="!busy"
    @close="emit('close')"
  >
    <div class="preferences">
      <aside class="prefs-nav">
        <h2>设置</h2>
        <nav aria-label="设置分类">
          <button :aria-pressed="page === 'models'" :disabled="busy" @click="go('models')">
            <Boxes />模型服务
          </button>
          <button :aria-pressed="page === 'advanced'" :disabled="busy" @click="go('advanced')">
            <SlidersHorizontal />高级
          </button>
        </nav>
        <small
          >CodePilot <span>v{{ setup.version }}</span></small
        >
      </aside>
      <section class="prefs-main">
        <header>
          <button
            v-if="detail"
            aria-label="返回模型服务"
            title="返回模型服务"
            class="icon settings-back"
            :disabled="busy"
            @click="go('models')"
          >
            <ArrowLeft />
          </button>
          <h2>{{ detail?.name || (page === 'models' ? '模型服务' : '高级') }}</h2>
          <button class="icon prefs-close" aria-label="关闭设置" :disabled="busy" @click="emit('close')">
            <X />
          </button>
        </header>
        <div class="prefs-content" ref="pane">
          <AgentPreferences
            v-if="page === 'advanced'"
            :provider="setup.providers.find((p) => p.id === choice?.provider)"
            :policy="policy"
            :limit="limit"
            :setup="setup"
            @save="(policy, limit) => emit('save', policy, limit)"
            @close="emit('close')"
          />
          <ProviderDetail
            v-else-if="detail"
            :key="detail.id"
            :provider="detail"
            :start-editing="editing"
            :setup="setup"
            :locked="locked"
            :online="online"
            :choice="choice"
            :has-project="hasProject"
            @busy="busy = $event"
            @back="go('models')"
            @catalog="emit('catalog', $event)"
            @pick="emit('pick', $event)"
            @removed="removed"
          />
          <div v-else class="provider-directory">
            <div v-if="setup.offline" class="prefs-notice">当前服务以离线模式启动，无法使用模型。</div>
            <div v-else-if="services.length" class="default-line">
              <label for="model-default">新对话默认模型</label>
              <span class="default-choice">
                <ProviderMark v-if="defaultAvailable && defaultModel" :provider="defaultModel.provider" />
                <span>{{
                  defaultAvailable && defaultModel ? modelLabel(defaultModel, services) : '选择模型'
                }}</span><ChevronDown />
                <select
                  id="model-default"
                  aria-label="新对话默认模型"
                  :value="defaultAvailable ? defaultModel?.model : ''"
                  @change="changeDefault"
                >
                  <option value="" v-if="!defaultAvailable" disabled>选择模型</option>
                  <optgroup v-for="p in services" :key="p.id" :label="p.name">
                    <option v-for="m in p.models" :key="m.id" :value="m.id">{{ m.name }}</option>
                  </optgroup>
                </select>
              </span>
            </div>
            <div v-else class="prefs-notice">选择服务商，添加 API Key</div>
            <div class="service-list">
              <button
                v-for="p in setup.providers"
                :key="p.id"
                :data-service="p.id"
                :aria-label="(p.configured ? '管理 ' : '添加 ') + p.name"
                @click="go('models', p)"
              >
                <ProviderMark :provider="p.id" />
                <span class="service-name"
                  ><strong>{{ p.name }}</strong
                  ><small>{{ p.models.map((m) => m.name).join(' · ') }}</small></span
                >
                <span v-if="p.configured" class="service-ready"><Check />已配置</span>
                <span class="service-unavailable" v-else-if="p.source === 'unreadable'">密钥失效</span>
                <span class="service-unavailable" v-else-if="p.source === 'conflict'">密钥重复</span>
                <span class="service-add" v-else-if="!setup.offline"><Plus />添加</span>
                <ChevronRight
                  v-if="
                    p.configured || setup.offline || p.source === 'unreadable' || p.source === 'conflict'
                  "
                  class="service-next"
                />
              </button>
            </div>
          </div>
        </div>
      </section>
    </div>
  </ElDialog>
</template>
