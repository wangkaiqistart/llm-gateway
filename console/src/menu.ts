// ============================================================================
// 菜单数据：与 docs/console 原型的 menu 数组一致（12 项 + 3 个分组标题）。
// M1 阶段除概览外的页面都是占位；M2 接入三个真数据页。
// ============================================================================

export interface MenuEntry {
  path: string
  label: string
  icon: string
  /** 出现在该项之前的分组标题（原型侧栏的「模型服务/接入管理/开发工具」） */
  group?: string
}

export const menu: MenuEntry[] = [
  { path: '/', label: '运行概览', icon: 'layout-dashboard' },
  { path: '/logs', label: '调用日志', icon: 'scroll-text' },
  { path: '/usage', label: '用量与成本', icon: 'chart-no-axes-combined' },
  { path: '/providers', label: '供应商', icon: 'server', group: '模型服务' },
  { path: '/models', label: '模型列表', icon: 'boxes' },
  { path: '/routes', label: '模型路由', icon: 'workflow' },
  { path: '/prompts', label: 'Prompt 模板', icon: 'file-text' },
  { path: '/apps', label: '应用管理', icon: 'blocks', group: '接入管理' },
  { path: '/keys', label: 'API 密钥', icon: 'key-round' },
  { path: '/playground', label: '在线调试', icon: 'square-terminal', group: '开发工具' },
  { path: '/compare', label: '模型对比', icon: 'git-compare-arrows' },
  { path: '/settings', label: '系统设置', icon: 'settings' },
]
