// ============================================================================
// 占位页：8 个无后端数据来源的页面统一渲染（FR-020——诚实标注边界，
// 不显示伪造数据）。各页的“依赖说明”在调用处传入。
// ============================================================================

import { Icon } from '../../components/basics'

export function PlaceholderPage({ title, depends }: { title: string; depends: string }) {
  return (
    <>
      <div className="head">
        <div className="row title">
          <h1>{title}</h1>
        </div>
      </div>
      <section className="box">
        <div className="empty" style={{ padding: '64px 16px' }}>
          <Icon name="compass" size={28} />
          <p style={{ marginTop: 12 }}>该页面依赖后续接口，当前为规划占位</p>
          <small>{depends}</small>
        </div>
      </section>
    </>
  )
}

/** 各占位页依赖说明（menu 路径 → 依赖文案） */
export const placeholderDepends: Record<string, string> = {
  '/providers': '供应商配置来自 gateway.yaml 静态文件，只读浏览接口属 M4（/admin/config）',
  '/models': '模型与价格配置来自 gateway.yaml 静态文件，只读浏览接口属 M4（/admin/config）',
  '/routes': '路由配置只读可先行接入，写操作（权重/停用）需配置热更新方案评审（M5+）',
  '/prompts': '/v1/prompts CRUD API 已具备，页面接入属 M3',
  '/apps': '依赖应用管理 API（应用实体尚不存在，M5+ 规划）',
  '/keys': '依赖应用管理 API 与密钥轮换接口（M5+ 规划）',
  '/playground': 'SSE 调试接入属 M3；业务密钥将存于 sessionStorage（方案已定）',
  '/compare': '并行调用与结果对比接入属 M3',
}
