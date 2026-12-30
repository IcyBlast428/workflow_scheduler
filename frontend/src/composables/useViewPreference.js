import { computed, inject, provide, ref, shallowRef, watch } from 'vue';
import { readPreference, writePreference } from '../workspacePreferences.js';

const preferencesKey = Symbol('view preferences');

// Keep display choices in memory even when browser storage is unavailable.
// Only explicit changes to these fields are persisted, never a whole form or route.
export function provideViewPreferences(account) {
  const key = computed(() => account() ? 'wfs:views:v1:' + account() : '');
  const values = shallowRef({});
  function read() {
    const saved = key.value && readPreference(key.value, {});
    return saved && typeof saved === 'object' && !Array.isArray(saved) ? saved : {};
  }
  watch(key, () => { values.value = read(); }, { immediate: true, flush: 'sync' });

  function preference(name, fallback, choices = [true, false]) {
    const valid = value => typeof choices === 'function' ? choices(value) : choices.includes(value);
    return computed({
      get() {
        const value = values.value[name];
        return valid(value) ? value : fallback;
      },
      set(value) {
        if (!valid(value)) return;
        values.value = { ...values.value, [name]: value };
        // Merge only the changed field so another tab's choices survive.
        if (key.value) writePreference(key.value, { ...read(), [name]: value });
      },
    });
  }
  provide(preferencesKey, preference);
  return preference;
}

export function useViewPreference(name, fallback, choices) {
  const preference = inject(preferencesKey, null);
  return preference ? preference(name, fallback, choices) : ref(fallback);
}
