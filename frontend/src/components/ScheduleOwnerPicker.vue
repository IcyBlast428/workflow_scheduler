<template>
  <div class="form-row">
    <span class="owner-field-label">负责人</span>
    <button
      id="schedule-owner"
      class="btn owner-picker-trigger"
      type="button"
      :aria-expanded="expanded"
      aria-controls="schedule-owner-options"
      :disabled="disabled"
      @click="toggle"
    >
      选择负责人
      <ActionIcon :name="expanded ? 'up' : 'down'" />
    </button>
    <ul v-if="selectedIds.length" class="owner-selection" aria-label="已选负责人">
      <li v-for="id in selectedIds" :key="id">
        <button
          class="filter-chip owner-selection-item"
          type="button"
          :aria-label="`移除${ownerLabels.get(id)}`"
          :disabled="disabled"
          @click="selectedIds = selectedIds.filter((selected) => selected !== id)"
        >
          {{ ownerLabels.get(id) }}
          <ActionIcon name="close" />
        </button>
      </li>
    </ul>
    <p v-else-if="legacyOwner" class="hint owner-selection">
      原负责人为 {{ legacyOwner }}。可以从通讯录重新选择。
    </p>
    <div v-show="expanded" id="schedule-owner-options" class="owner-picker">
      <p v-if="directory.loading" class="hint" role="status">正在读取负责人通讯录…</p>
      <template v-else-if="directory.error">
        <p class="hint" role="status">暂时无法读取负责人通讯录。</p>
        <button class="btn" type="button" :disabled="disabled" @click="$emit('load')">重试</button>
      </template>
      <p v-else-if="directory.data && !directory.data.configured" class="hint" role="status">
        管理员尚未配置负责人通讯录。
      </p>
      <template v-else-if="directory.data">
        <label for="schedule-owner-search">搜索姓名</label>
        <input
          id="schedule-owner-search"
          v-model.trim="search"
          class="input"
          type="search"
          :disabled="disabled"
          @keydown.enter.prevent
        />
        <ul v-if="matchingOwners.length" class="owner-options" aria-label="可选负责人">
          <li v-for="person in matchingOwners.slice(0, resultLimit)" :key="person.id">
            <label class="checkbox-row">
              <input v-model="selectedIds" type="checkbox" :value="person.id" :disabled="disabled" />
              <span>{{ person.label }}</span>
            </label>
          </li>
        </ul>
        <p v-else class="hint" role="status">没有符合条件的负责人。</p>
        <p v-if="matchingOwners.length > resultLimit" class="hint">
          可搜索姓名以查看更多选项。
        </p>
      </template>
    </div>
  </div>
</template>

<script setup>
import ActionIcon from './ActionIcon.vue';
import { computed, ref } from 'vue';

const props = defineProps({
  directory: { type: Object, required: true },
  ownerLabels: { type: Map, required: true },
  legacyOwner: { type: String, default: '' },
  disabled: Boolean,
});
const selectedIds = defineModel({ type: Array, required: true });
const emit = defineEmits(['load']);
const expanded = ref(false);
const search = ref('');
const resultLimit = 50;
const matchingOwners = computed(() => {
  const needle = search.value.toLocaleLowerCase();
  return (props.directory.data?.items || []).filter((person) =>
    person.name.toLocaleLowerCase().includes(needle),
  );
});

function toggle() {
  expanded.value = !expanded.value;
  if (expanded.value) emit('load');
}
</script>

<style scoped>
.owner-field-label { min-height: 20px; line-height: 20px; color: var(--muted-strong); font-size: 13px; font-weight: 700; }
.owner-picker-trigger { display: flex; width: 100%; align-items: center; justify-content: space-between; gap: 8px; text-align: left; }
.form-row .hint { margin: 0; font-size: 12px; }
.owner-selection { display: flex; flex-wrap: wrap; gap: 6px; margin: 0; padding: 0; list-style: none; overflow-wrap: anywhere; }
.owner-selection > li { min-width: 0; max-width: 100%; }
.owner-selection-item { display: inline-flex; max-width: 100%; gap: 6px; align-items: center; text-align: left; white-space: normal; }
.owner-picker {
  display: grid;
  gap: 8px;
  padding: 10px;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--input-bg);
}
.owner-options { display: grid; max-height: 240px; overflow: auto; margin: 0; padding: 0 4px; list-style: none; }
.owner-options .checkbox-row { display: flex; min-height: 40px; padding: 4px 0; overflow-wrap: anywhere; }
</style>
