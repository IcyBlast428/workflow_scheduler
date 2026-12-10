<template>
  <section class="surface-card cluster-overview" aria-labelledby="cluster-overview-heading">
    <header class="cluster-heading">
      <h2 id="cluster-overview-heading">集群运行</h2>
      <div v-if="nodes.length" class="cluster-health">
        <span v-if="stale" class="cluster-stale">数据暂未刷新</span>
        <span v-if="cluster.pending">待启动 <strong>{{ cluster.pending }}</strong></span>
        <span>在线 <strong>{{ onlineCount }}/{{ nodes.length }}</strong></span>
      </div>
    </header>
    <p v-if="cluster.error" class="cluster-limited" role="status">{{ cluster.error }}</p>
    <div v-else class="cluster-topology" :class="{ branched: nodes.length <= 3 }"
      :style="{ '--node-columns': Math.min(nodes.length, 3) }">
      <div class="cluster-hub" :class="{ 'has-leader': leader }">
        <span class="hub-symbol" aria-hidden="true"></span>
        <span>{{ leader ? '主调度器' : '正在等待调度器接管' }}</span>
        <strong v-if="leader" :title="leader.name">{{ label(leader) }}</strong>
      </div>
      <div class="cluster-nodes">
        <article v-for="node in nodes" :key="node.name" class="cluster-node"
          :class="{ 'is-leader': node.name === cluster.leader }">
          <div class="node-summary">
            <header class="node-heading">
              <div class="node-identity">
                <span class="node-symbol" aria-hidden="true"></span>
                <div class="node-address">
                  <h3>{{ label(node) }}</h3>
                  <span v-if="aliases.has(node.name)" class="node-hostname">{{ node.name }}</span>
                </div>
              </div>
              <span class="node-state" :class="{ 'is-online': node.online }">{{ node.online ? '在线' : '未在线' }}</span>
            </header>
            <dl class="node-load"
              :aria-label="node.resources?.scope === 'cgroup' ? '节点容器资源用量' : '节点资源用量'"
              :title="node.resources?.scope === 'cgroup' ? '容器节点用量占其可用 CPU 和内存容量的比例' : undefined">
              <div v-for="metric in loads(node)" :key="metric.label" class="node-meter" :class="metric.tone"
                :style="{ '--meter-level': (metric.value ?? 0) + '%' }">
                <dt>{{ metric.label }}</dt>
                <dd>{{ metric.value === null ? '—' : percent.format(metric.value) + '%' }}</dd>
              </div>
            </dl>
          </div>
          <div>
            <ResourcePeakReview :node="node.name" :node-label="label(node)" :metrics="node.timeline || {}"
              :window-end="cluster.window_end" loaded @execution="(runId, history) => $emit('execution', runId, history)" />
            <div class="node-workload">
              <template v-if="node.runs.length">
                <h4>{{ node.online && !stale ? '正在执行' : '上次观察到' }} <strong>{{ node.runs.length }}</strong></h4>
                <ul class="node-runs">
                  <li v-for="run in node.runs" :key="run.run_id">
                    <button class="node-run" type="button" @click="$emit('execution', run.run_id)">
                      <span class="node-run-name">{{ run.task_name || run.pid }}</span>
                      <time v-if="run.start_time" :title="displayDateTime(run.start_time)">{{ clockTime(run.start_time) }}</time>
                      <span class="node-run-arrow" aria-hidden="true"></span>
                    </button>
                  </li>
                </ul>
              </template>
              <p v-else>{{ node.online ? '暂无运行任务' : '暂无可确认的运行任务' }}</p>
            </div>
          </div>
        </article>
      </div>
    </div>
    <p v-if="cluster.truncated" class="cluster-limited">仅显示最近启动的部分执行。</p>
  </section>
</template>

<script setup>
import { computed } from 'vue';
import ResourcePeakReview from './ResourcePeakReview.vue';
import { clusterNodeAliases } from '../clusterNodes.js';
import { displayDateTime } from '../timebase.js';

const props = defineProps({
  cluster: { type: Object, required: true },
  stale: Boolean,
});
defineEmits(['execution']);

const percent = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 1 });
const metrics = [{ key: 'cpu', label: 'CPU' }, { key: 'memory', label: '内存' }];
const nodes = computed(() => props.cluster.nodes || []);
const leader = computed(() => nodes.value.find(node => node.name === props.cluster.leader));
const onlineCount = computed(() => nodes.value.filter(node => node.online).length);
const aliases = computed(() => clusterNodeAliases(nodes.value));

function label(node) {
  return aliases.value.get(node.name) || node.name;
}

function loads(node) {
  const resources = node.online && !props.stale ? node.resources : null;
  return metrics.map(({ key, label }) => {
    const sample = resources?.[key];
    const value = Number.isFinite(sample) && sample >= 0 && sample <= 100 ? sample : null;
    const tone = value >= 90 ? 'load-high' : value >= 75 ? 'load-elevated' : '';
    return { label, value, tone };
  });
}

function clockTime(value) {
  return displayDateTime(value).split(' ').at(-1);
}
</script>

<style scoped>
.cluster-overview {
  container-type: inline-size;
  background: radial-gradient(ellipse at 50% 12%, var(--brand-soft), transparent 58%), var(--panel-soft);
}
.cluster-heading,
.cluster-health,
.cluster-hub,
.node-heading,
.node-identity {
  display: flex;
  align-items: center;
}
.cluster-heading {
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 16px;
}
.cluster-heading h2 { margin: 0; font-size: 16px; }
.cluster-health {
  flex-wrap: wrap;
  gap: 8px 14px;
  color: var(--muted);
  font-size: 12px;
}
.cluster-health strong { color: var(--ink); font-variant-numeric: tabular-nums; }
.cluster-stale { color: var(--warning-ink); }
.cluster-topology {
  --node-gap: 12px;
  --branch-height: 16px;
  display: grid;
  margin-top: 12px;
}
.cluster-hub {
  position: relative;
  justify-self: center;
  max-width: 100%;
  gap: 8px;
  padding: 6px 12px;
  border: 1px solid var(--line);
  border-radius: 100px;
  background: var(--panel);
  color: var(--muted-strong);
  font-size: 12px;
  overflow-wrap: anywhere;
}
.cluster-hub.has-leader {
  border-color: color-mix(in srgb, var(--brand) 45%, var(--line));
  color: var(--brand-strong);
}
.hub-symbol {
  flex: none;
  width: 7px;
  height: 7px;
  transform: rotate(45deg);
  background: currentColor;
  border-radius: 1px;
}
.cluster-nodes {
  display: grid;
  grid-template-columns: repeat(var(--node-columns), minmax(0, 1fr));
  gap: var(--node-gap);
  margin-top: var(--node-gap);
}
.branched .cluster-nodes { margin-top: calc(2 * var(--branch-height)); }
.branched .cluster-hub::after,
.branched .cluster-node::before {
  content: '';
  position: absolute;
  left: 50%;
  width: 1px;
  height: var(--branch-height);
  background: var(--line-strong);
}
.branched .cluster-hub::after { top: 100%; }
.branched .cluster-node::before { bottom: 100%; }
.branched .cluster-node::after {
  content: '';
  position: absolute;
  top: calc(-1 * var(--branch-height) - 1px);
  left: -1px;
  right: calc(-1 * var(--node-gap) - 1px);
  border-top: 1px solid var(--line-strong);
}
.branched .cluster-node:first-child::after { left: 50%; }
.branched .cluster-node:last-child::after { right: 50%; }
.cluster-node {
  position: relative;
  min-width: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  grid-template-rows: subgrid;
  grid-row: span 2;
  row-gap: 0;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--panel);
}
.cluster-node.is-leader { border-color: color-mix(in srgb, var(--brand) 55%, var(--line)); }
.node-heading {
  min-height: 58px;
  justify-content: space-between;
  gap: 8px;
  padding: 10px 12px;
}
.node-identity { min-width: 0; gap: 9px; }
.node-symbol {
  position: relative;
  width: 22px;
  height: 23px;
  flex: none;
  color: var(--muted);
}
.is-leader .node-symbol { color: var(--brand); }
.node-symbol::before, .node-symbol::after {
  content: '';
  position: absolute;
  inset-inline: 0;
  height: 9px;
  border: 1px solid currentColor;
  border-radius: 3px;
  background: radial-gradient(circle at 4px 50%, currentColor 0 1px, transparent 1.5px);
}
.node-symbol::before { top: 1px; }
.node-symbol::after { bottom: 1px; }
.node-address { min-width: 0; overflow-wrap: anywhere; }
.node-address h3 { margin: 0; font-size: 14px; line-height: 1.3; }
.node-hostname { display: block; margin-top: 2px; color: var(--muted); font-size: 11px; }
.node-state {
  flex: none;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: var(--muted);
  font-size: 11px;
}
.node-state::before {
  content: '';
  width: 6px;
  height: 6px;
  border: 1px solid currentColor;
  border-radius: 50%;
}
.node-state.is-online { color: var(--success); }
.node-state.is-online::before { background: currentColor; }
.node-load {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  margin: 0;
  padding: 0 12px 12px;
}
.node-meter {
  --load-color: var(--success);
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 4px 8px;
  align-items: baseline;
  min-width: 0;
  font-size: 11px;
  color: var(--muted);
}
.node-meter dd {
  margin: 0;
  justify-self: end;
  color: var(--ink);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.node-meter.load-elevated { --load-color: var(--warning); }
.node-meter.load-elevated dd { color: var(--warning-ink); }
.node-meter.load-high { --load-color: var(--danger); }
.node-meter.load-high dd { color: var(--danger); }
.node-meter::after {
  content: '';
  grid-column: 1 / -1;
  height: 4px;
  border-radius: 10px;
  background: linear-gradient(to right, var(--load-color) var(--meter-level), var(--line) var(--meter-level));
}
.node-workload {
  padding: 10px 12px;
  border-top: 1px solid var(--line);
  font-size: 12px;
}
.node-workload h4, .node-workload p, .cluster-limited { margin: 0; color: var(--muted); }
.node-workload h4 { font-size: 12px; font-weight: 500; }
.node-workload strong { margin-left: 3px; color: var(--success); }
.node-runs { display: grid; gap: 5px; margin: 6px 0 0; padding: 0; list-style: none; }
.node-run {
  display: flex;
  align-items: center;
  gap: 7px;
  width: 100%;
  min-height: 32px;
  padding: 4px 8px;
  border: 1px solid var(--line);
  border-inline-start: 2px solid var(--success);
  border-radius: 4px;
  background: var(--panel-soft);
  color: var(--ink);
  text-align: left;
}
.node-run:hover { background: var(--row-hover); }
.node-run-name { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.node-run time { color: var(--muted); font: 11px var(--mono); }
.node-run-arrow {
  width: 5px;
  height: 5px;
  border: solid var(--muted);
  border-width: 1px 1px 0 0;
  transform: rotate(45deg);
}
.cluster-limited { margin-top: 10px; font-size: 12px; }

@container (max-width: 740px) {
  .cluster-hub { justify-self: start; }
  .cluster-topology .cluster-nodes { grid-template-columns: 1fr; margin-top: 10px; }
  .cluster-hub::after, .cluster-node::before, .cluster-node::after { display: none; }
}
</style>
