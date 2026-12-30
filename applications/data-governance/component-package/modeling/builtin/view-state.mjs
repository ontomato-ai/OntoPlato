import { watch } from 'vue'
import { useMember, useMemberParam } from '@ontomato/sdk/panel'

// The single-component distribution has no placement ports. Only the
// built-in member owning this input participates in public state updates.
export function connectView(key, local, apply, valid) {
  if (!useMember().projection.inputs?.[key]) return
  const port = useMemberParam(key)
  watch(port.value, value => {
    if (valid(value) && value !== local.value) apply(value)
  }, { immediate: true })
  watch(local, value => {
    if (valid(value) && value !== port.value.value) void port.set(value)
  })
}
