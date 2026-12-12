// IDs map to the packaged, read-only projects served by /packages/example.
// The editable snippets in TaskWritingGuide are a separate library.
export const templates = [
  { id: 'outputs', name: '文件输出', folder: 'file_output', type: '入门',
    description: '用 Python 标准库生成 CSV、JSON 和日志，适合验证首次执行。', expect: '在执行输出中查找 report.csv、summary.json 和 report.log。' },
  { id: 'nested', name: '多层目录', folder: 'nested_report', type: '入门',
    description: '从根入口导入子模块，读取项目中的资源文件。', expect: '保留 report_job 子目录，发布入口选择根目录的 main.py。' },
  { id: 'report_flow', name: '参数报表', type: '报表',
    description: '通过运行参数选择区域，生成多文件报表。', expect: '可手动传入 region 参数，再检查 CSV 和 JSON 结果。' },
  { id: 'business_backfill', name: '业务日期补跑', type: '报表',
    description: '按业务日期生成结果，重复补跑时覆盖当日文件。', expect: '选择补跑日期，检查对应日期的输出。' },
  { id: 'retry_once', name: '自动重试', type: '调度',
    description: '模拟首次执行失败，观察正式运行的重试记录。', expect: '首次失败符合预期。发布后需单独确认幂等性并配置重试策略。' },
  { id: 'queue_observer', name: '排队与资源', type: '调度',
    description: '观察任务等待、进度日志、超时和资源曲线。', expect: '先用默认参数短暂运行，在执行记录中查看进度日志。' },
  { id: 'business_connection', name: '业务连接模板（需配置）', type: '数据库',
    description: '通过 NewDB 查询业务测试库的示例表。', expect: '先准备 demo_task_metrics 表，为 demo_business 配置测试连接替换。', warning: true },
  { id: 'database_transaction', name: '多表事务与 DDL', type: '数据库',
    description: '在同一事务内写入两张表，演示提交与回滚。', expect: '会删除并写入示例表的当日数据。仅在隔离测试库准备表并配置 demo_business 测试连接。', warning: true },
];

export function directoryError({ root, group, folder }, { task_roots: roots, tasks: bindings }) {
  if (!root || !roots.includes(root)) return '请选择已配置的任务根目录。';
  for (const [label, value] of [['任务分类', group], ['任务目录名', folder]]) {
    if (!value) return '请填写' + label + '。';
    if (!/^[\p{L}\p{N}-][\p{L}\p{N}_-]{0,79}$/u.test(value)) {
      return label + '限 1 至 80 个字母、汉字、数字、下划线或连字符，不能以下划线开头。';
    }
  }
  const path = [root, group, folder].join('/').toLowerCase();
  if (Array.from(path + '/main.py').length > 500) return '入口路径超过 500 个字符，请缩短目录。';
  const overlaps = other => path === other || path.startsWith(other + '/') || other.startsWith(path + '/');
  if (roots.some(other => other.toLowerCase().startsWith(root.toLowerCase() + '/') && overlaps(other.toLowerCase()))) {
    return '此路径与其他任务根目录重叠，请更换分类或目录。';
  }
  if (bindings.some(item => item.path && overlaps(item.path.toLowerCase()))) return '该路径已与现有任务绑定，请更换目录。';
  return '';
}
