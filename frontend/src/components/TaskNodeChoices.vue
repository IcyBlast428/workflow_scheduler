<template>
  <div class="node-choices" role="group" :data-task="row.id" :aria-label="(row.name || row.id) + ' 的执行节点'" :aria-busy="Boolean(edit)">
    <small v-if="row.placement.locked" class="node-caption">已锁定</small>
    <label v-for="option in choices" :key="option.name" class="node-choice"
      :class="{ checked: selected.includes(option.name) }"
      :title="option.name + (option.removed ? ' · 已移出集群' : option.online ? ' · 在线' : ' · 离线')">
      <input type="checkbox" :aria-label="option.name" :data-node="option.name" :checked="selected.includes(option.name)"
        :disabled="!editable || row.placement.locked || ((option.removed || row.placement.eligible === false) && !selected.includes(option.name))"
        @change="toggle(option.name, $event.target.checked)">
      <span>{{ option.label }}</span><small v-if="option.removed || !option.online">{{ option.removed ? '已移出' : '离线' }}</small>
    </label>
  </div>
</template>

<script setup>
import { computed } from 'vue';
const props = defineProps({
  row: {type: Object, required: true}, options: {type: Array, required: true}, edit: Object, editable: Boolean,
});
const emit = defineEmits(['change']);
const selected = computed(() => props.edit?.nodes ?? props.row.placement.nodes ?? (props.row.placement.node ? [props.row.placement.node] : []));
const choices = computed(() => [
  ...props.options,
  ...selected.value.filter(name => !props.options.some(option => option.name === name))
    .map(name => ({name, label: name, removed: true})),
]);
function toggle(name, checked) {
  const next = new Set(selected.value);
  if (checked) next.add(name);
  else next.delete(name);
  emit('change', choices.value.filter(option => next.has(option.name)).map(option => option.name));
}
</script>

<style scoped>
.node-choices { display: flex; flex-direction: column; align-items: flex-start; gap: 1px; min-width: 0; }
.node-caption { color: var(--muted); font-size: 11px; }
.node-choice { display: inline-flex; align-items: center; gap: 5px; max-width: 100%; min-height: 20px; color: var(--muted-strong); font-size: 12px; cursor: pointer; }
.node-choice.checked { color: var(--brand-strong); }
.node-choice:has(:disabled) { cursor: default; }
.node-choice input { flex: none; width: 12px; height: 12px; margin: 0; accent-color: var(--brand); }
.node-choice span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.node-choice small { flex: none; font-size: 10px; color: var(--muted); }
.node-choice:focus-within { outline: 2px solid var(--brand); outline-offset: 1px; }
@media (pointer: coarse) { .node-choice { min-height: 30px; } }
</style>
