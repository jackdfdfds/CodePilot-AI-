import { computed, onBeforeUnmount, onMounted, reactive, shallowRef, type Ref } from 'vue'
import type { ModelCatalog, ModelChoice, Run, Setup } from './types'
import { request } from './useWorkbench'

const storageKey = 'cp.defaultModel'
function readDefault(): ModelChoice | undefined {
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey) || 'null')
    if (typeof saved?.provider === 'string' && typeof saved?.model === 'string') {
      return { provider: saved.provider, model: saved.model }
    }
  } catch {
    // A stale browser preference cannot determine a request URL.
  }
}

export function useModels(
  setup: Ref<Setup | undefined>,
  draftKey: Ref<string>,
  current: Ref<Run | undefined>,
) {
  const preferred = shallowRef(readDefault())
  const overrides = reactive<Record<string, ModelChoice>>({})
  const providers = computed(() => setup.value?.providers || [])
  function known(value?: ModelChoice) {
    if (!value) return
    const service = providers.value.find((p) => p.id === value.provider)
    if (!service) return
    // Keep a legacy conversation with its own provider, even when its old model has retired.
    const model = service.models.find((m) => m.id === value.model) || service.models[0]
    return { provider: service.id, model: model.id }
  }
  const defaultModel = computed(() => {
    const service = providers.value.find((p) => p.configured)
    return known(preferred.value) || (service && { provider: service.id, model: service.models[0].id })
  })
  const choice = computed(
    () => known(overrides[draftKey.value]) || known(current.value) || defaultModel.value,
  )
  const service = computed(() => providers.value.find((p) => p.id === choice.value?.provider))
  function pickModel(value: ModelChoice) {
    if (draftKey.value) overrides[draftKey.value] = { provider: value.provider, model: value.model }
    else setDefault(value)
  }
  function setDefault(value: ModelChoice) {
    preferred.value = { provider: value.provider, model: value.model }
    localStorage.setItem(storageKey, JSON.stringify(preferred.value))
    if (!current.value) delete overrides[draftKey.value]
  }
  let generation = 0
  function applyCatalog(data: ModelCatalog) {
    generation++
    if (setup.value) setup.value = { ...setup.value, ...data }
  }
  async function refresh() {
    if (!setup.value) return
    const version = ++generation
    try {
      const info = await request<ModelCatalog>('providers')
      if (version === generation) applyCatalog(info)
    } catch {
      // The connection indicator handles server restarts and the server always rechecks credentials.
    }
  }
  function storage(e: StorageEvent) {
    if (e.key === storageKey) preferred.value = readDefault()
  }
  onMounted(() => {
    window.addEventListener('focus', refresh)
    window.addEventListener('storage', storage)
  })
  onBeforeUnmount(() => {
    generation++
    window.removeEventListener('focus', refresh)
    window.removeEventListener('storage', storage)
  })
  return {
    choice,
    service,
    defaultModel,
    providers,
    pickModel,
    setDefault,
    applyCatalog,
    clearChoice: (key: string) => {
      delete overrides[key]
    },
  }
}
