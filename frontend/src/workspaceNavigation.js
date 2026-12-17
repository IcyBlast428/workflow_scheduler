export const navItems = [
  {
    id: 'dashboard',
    label: '总览',
    iconPaths: [
      'M4 3h5a1 1 0 0 1 1 1v6a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1Z',
      'M15 3h5a1 1 0 0 1 1 1v3a1 1 0 0 1-1 1h-5a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1Z',
      'M4 15h5a1 1 0 0 1 1 1v4a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-4a1 1 0 0 1 1-1Z',
      'M15 12h5a1 1 0 0 1 1 1v7a1 1 0 0 1-1 1h-5a1 1 0 0 1-1-1v-7a1 1 0 0 1 1-1Z',
    ],
  },
  {
    id: 'tasks',
    label: '任务列表',
    iconPaths: [
      'M10 6h11M10 12h11M10 18h11',
      'm3 5 1.5 1.5L7 4M3 12h3M3 18h3',
    ],
  },
  { id: 'queue', label: '执行队列', iconPaths: ['M8 6h12','M8 12h12','M8 18h7','M3 6h1','M3 12h1','M3 18h1','M18 16v5m-2-2 2 2 2-2'] },
  {
    id: 'matrix',
    label: '任务执行',
    iconPaths: ['M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 0 1 19 0Z', 'M10 8v8l6-4Z'],
  },
  {
    id: 'taskLogs',
    label: '执行记录',
    iconPaths: [
      'M7 4.5h7l3 3v12H7z',
      'M14 4.5v4h4',
      'M9.5 12h5',
      'M9.5 15.5h5',
    ],
  },
  {
    id: 'systemLogs',
    label: '平台事件',
    iconPaths: ['M12 3.8l7 4v8.4l-7 4-7-4V7.8z', 'M12 8v5', 'M12 16.3v.2'],
  },
  {
    id: 'packages',
    label: '任务示例与文档',
    iconPaths: ['M3 7l9-4 9 4-9 4z', 'M3 7v10l9 4 9-4V7', 'M12 11v10'],
  },
  {
    id: 'repository',
    label: '依赖仓库',
    iconPaths: ['M4 5h16v5H4z','M4 14h16v5H4z','M8 7.5h.01','M8 16.5h.01','M12 10v4'],
  },
  {
    id: 'admin',
    label: '平台设置',
    iconPaths: ['M12 8a4 4 0 1 0 0 8a4 4 0 1 0 0-8','M9 3h6l1 3 3 1 2 5-2 5-3 1-1 3H9l-1-3-3-1-2-5 2-5 3-1z'],
  },
  { id: 'gitlab', label: '代码更新', iconPaths: ['M7 4v11a4 4 0 0 0 4 4h6', 'M17 4v4a4 4 0 0 1-4 4H7', 'M4 4a3 3 0 1 0 6 0a3 3 0 1 0-6 0', 'M14 4a3 3 0 1 0 6 0a3 3 0 1 0-6 0'] },
  {id:'assistant', label:'AI 助手', iconPaths:['M10 4Q11 12 19 13Q11 14 10 22Q9 14 1 13Q9 12 10 4Z','M19 2v6m-3-3h6']},
  {id: 'connections', label: '数据库连接', iconPaths: ['M4 6c0-4 16-4 16 0s-16 4-16 0','M4 6v12c0 4 16 4 16 0V6','M4 12c0 4 16 4 16 0']},
];
