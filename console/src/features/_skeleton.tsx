// ============================================================================
// 占位页面（M1 骨架期）：概览/日志/用量三页的临时占位，M2（T024/T026/T030）
// 会替换为真实数据实现。保证骨架期路由可达、布局不破。
// ============================================================================

export function OverviewPage() {
  return <SkeletonPage title="运行概览" note="真实数据接入属 M2（T024）" />
}

export function LogsPage() {
  return <SkeletonPage title="调用日志" note="真实数据接入属 M2（T026）" />
}

export function UsagePage() {
  return <SkeletonPage title="用量与成本" note="真实数据接入属 M2（T030）" />
}

function SkeletonPage({ title, note }: { title: string; note: string }) {
  return (
    <>
      <div className="head">
        <div className="row title">
          <h1>{title}</h1>
        </div>
      </div>
      <section className="box">
        <div className="empty" style={{ padding: '64px 16px' }}>
          <p>{note}</p>
        </div>
      </section>
    </>
  )
}
