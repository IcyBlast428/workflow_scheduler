<template>
  <header>
    <h4>业务连接与试运行映射</h4>
    <button type="button" class="btn" @click="$emit('policy')">编辑声明与映射</button>
  </header>
  <p class="hint">声明用于记录任务依赖。正式执行使用已授权的连接，试运行只提供映射后的测试连接。</p>
  <p v-if="loading" role="status">正在核对连接…</p>
  <p v-else-if="error" class="inline-alert danger" role="alert">{{ error }}</p>
  <p v-else-if="!rows.length" class="hint">暂无连接声明、授权或试运行映射。</p>
  <table v-else aria-label="业务连接权限对照">
    <thead><tr><th>连接标识</th><th>任务声明</th><th>正式授权</th><th>试运行使用</th></tr></thead>
    <tbody>
      <tr v-for="row in rows" :key="row.id">
        <td class="mono">{{ row.id }}</td>
        <td>{{ row.declared ? '已声明' : '未声明' }}</td>
        <td :class="{ attention:row.declared && !row.granted }">{{ row.granted ? '已授权' : '未授权' }}</td>
        <td>{{ row.test || '未映射' }}</td>
      </tr>
    </tbody>
  </table>
  <p v-if="changed" class="hint">最近一次授权变更 · {{ changed }}</p>
</template>

<script setup>
import { onMounted, ref } from 'vue';
import { api } from '../api';
import { displayDateTime } from '../timebase';

const props = defineProps({ pid:{ type:String, required:true } });
defineEmits(['policy']);
const loading = ref(false), error = ref(''), rows = ref([]), changed = ref('');
async function refresh() {
  if (loading.value) return;
  loading.value = true;
  error.value = changed.value = '';
  try {
    const [policy, { grant }] = await Promise.all([api.operationalPolicy('task', props.pid), api.taskConnections(props.pid)]);
    const declared = new Set(policy.declared_connections);
    const authorized = new Set(grant.connections);
    const tests = new Map(Object.entries(policy.test_connections));
    const ids = new Set([...declared, ...authorized, ...tests.keys()]);
    rows.value = [...ids].sort().map(id => ({ id, declared:declared.has(id), granted:authorized.has(id), test:tests.get(id) }));
    if (grant.updated_at) changed.value = [grant.actor, displayDateTime(grant.updated_at)].filter(Boolean).join(' · ');
  } catch (err) {
    error.value = err.message || '连接核对失败，请刷新详情。';
  } finally {
    loading.value = false;
  }
}
onMounted(refresh);
defineExpose({ refresh });
</script>

<style scoped>
header {display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}
h4 {margin:0}
table {width:100%;table-layout:fixed;min-width:0}
td,th {padding:10px 6px;white-space:normal;overflow-wrap:anywhere}
.attention {color:var(--warning-ink);font-weight:600}
</style>
