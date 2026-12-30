<template>
  <section class="panel task-examples" aria-label="任务示例">
    <nav aria-label="任务接入导航" class="example-nav">
      <button class="btn ghost" type="button" @click="jump(start)">接入向导</button>
      <button class="btn ghost" type="button" @click="guide.reveal()">编写示例</button>
      <button class="btn ghost" type="button" @click="jump(database)">数据库用法</button>
      <button class="btn ghost" type="button" @click="jump(projects)">项目下载</button>
      <button class="btn ghost" type="button" @click="jump(assistant)">文档问答</button>
    </nav>
    <div class="panel-body examples-body">
      <div ref="start" tabindex="-1" class="destination">
        <TaskStarter v-model:draft="draft" @review="$emit('review', $event)" />
      </div>
      <TaskWritingGuide ref="guide" :confirm="confirm" open />
      <div ref="database" tabindex="-1" class="destination">
        <DatabaseUsageExamples kind="business" :connection-id="exampleConnection" :dialect="exampleDialect">
          <template #settings>
            <div class="database-example-settings">
              <label>示例连接标识<input class="input" v-model.trim="exampleConnection" maxlength="100" placeholder="例如 reports" autocomplete="off" /><small class="hint">替换为任务已获授权的连接标识；此处仅调整示例代码。</small></label>
              <label>示例数据库类型<select class="select" v-model="exampleDialect"><option value="mysql">MySQL / PolarDB / MariaDB</option><option value="postgresql">PostgreSQL</option><option value="gaussdb">GaussDB / DWS</option><option value="clickhouse">ClickHouse</option></select></label>
            </div>
          </template>
        </DatabaseUsageExamples>
      </div>
      <section ref="projects" tabindex="-1" class="destination surface-card" aria-labelledby="projects-title">
        <h3 id="projects-title">完整项目示例</h3>
        <p class="hint">下方 ZIP 只含项目文件，请解压到任务目录。需要完整的仓库路径时，使用上方接入向导。</p>
        <div class="project-grid">
          <article v-for="item in templates" :key="item.id">
            <strong>{{ item.name }}</strong>
            <p>{{ item.description }}</p>
            <small v-if="item.warning">{{ item.expect }}</small>
            <a class="btn" :href="'/api/taskinfo/packages/example?kind='+item.id" download
              :aria-label="'下载'+item.name+'示例'+(['outputs','nested'].includes(item.id)?' ZIP':'')">下载示例 ZIP</a>
          </article>
        </div>
        <p class="hint">依赖写在任务根目录的 requirements.txt。示例中的 settings.json 提供配置参考，导入代码时不会自动应用。</p>
      </section>
      <div ref="assistant" tabindex="-1" class="destination">
        <AiAnalysis kind="docs" title="询问 AI" />
      </div>
    </div>
  </section>
</template>
<script setup>
import { useViewPreference } from '../composables/useViewPreference.js';
import { ref } from 'vue';
import { templates } from '../taskStarter.js';
import TaskStarter from './TaskStarter.vue';
import AiAnalysis from './AiAnalysis.vue';
import TaskWritingGuide from './TaskWritingGuide.vue';
import DatabaseUsageExamples from './DatabaseUsageExamples.vue';

defineProps({ confirm: { type: Function, required: true } });
defineEmits(['review']);
const draft = defineModel('draft', { required: true });
const start = ref(null), guide = ref(null), database = ref(null), projects = ref(null), assistant = ref(null);
function jump(element) {
  element.focus({ preventScroll: true });
  element.scrollIntoView({ block: 'start' });
}
const exampleConnection = ref('reports');
const exampleDialect = useViewPreference('examples.dialect', 'postgresql', ['mysql', 'postgresql', 'gaussdb', 'clickhouse']);
</script>

<style scoped>
.examples-body { display: grid; gap: 24px; grid-template-columns: minmax(0,1fr); }
/* 面板只在页首裁出圆角。吸顶时导航铺满两侧，并压住页头底边，避免缩放后露缝。 */
.task-examples { --guide-offset: 144px; overflow: clip; }
.task-examples > .example-nav {
  position: sticky;
  top: var(--topbar-height);
  z-index: 4;
  padding: 10px var(--panel-padding);
  display: flex;
  gap: 4px 10px;
  flex-wrap: wrap;
  border-bottom: 1px solid var(--line);
  background: var(--panel-soft);
  border-radius: 0;
}
.example-nav button { padding: 6px 9px; }
.destination { min-width: 0; scroll-margin-top: var(--guide-offset); }
h3 { margin: 0; font-size: 16px; }
.project-grid, .database-example-settings { display: grid; grid-template-columns: repeat(auto-fit,minmax(min(236px,100%),1fr)); gap: 12px; min-width: 0; }
.project-grid article { padding: 14px; display: flex; flex-direction: column; gap: 10px; align-items: start; background: var(--panel-soft); border: 1px solid var(--line); border-radius: var(--radius); }
article p { margin: 0; color: var(--muted-strong); font-size: 13px; }
article small { color: var(--warning-ink); }
article a { margin-top: auto; min-height: 34px; padding: 5px 10px; font-size: 13px; }
.database-example-settings label { display: grid; gap: 8px; align-content: start; min-width: 0; }
.hint { font-size: 13px; line-height: 1.6; overflow-wrap: anywhere; }
@media (max-width: 980px) {
  .task-examples { --guide-offset: 110px; }
  .task-examples > .example-nav { top: 0; }
}
@media (max-height: 560px) {
  .task-examples > .example-nav { position: static; }
}
@media (max-width: 560px) {
  .task-examples > .example-nav { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 4px; }
  .example-nav button { padding-inline: 1px; font-size: 13px; }
}
</style>
