// ============================================================================
// 通用小组件：图标、状态标签、空态、抽屉壳——从原型对应元素平移。
// ============================================================================

/** 图标：引用 public/icons.svg 的 symbol 表（从原型整体平移）。
 *  注意路径要带 base 前缀（import.meta.env.BASE_URL 在 dev/build 下均为 '/console/'） */
export function Icon({ name, size = 18 }: { name: string; size?: number }) {
  return (
    <svg
      className="i"
      width={size}
      height={size}
      aria-hidden="true"
      style={{ width: size, height: size }}
    >
      <use href={`${import.meta.env.BASE_URL}icons.svg#i-${name}`} />
    </svg>
  )
}

/** 状态标签（.tag 样式：good=绿 / warn=橙 / bad=红） */
export function StatusTag({ text, tone = 'good' }: { text: string; tone?: 'good' | 'warn' | 'bad' }) {
  return <span className={`tag ${tone}`}>{text}</span>
}

/** 空态占位（.empty 样式） */
export function Empty({ text = '没有符合条件的记录' }: { text?: string }) {
  return <div className="empty">{text}</div>
}

/** 右侧详情抽屉壳（.drawer 样式；原型 dialog.drawer 的 React 版） */
export function DrawerShell({
  title,
  onClose,
  children,
}: {
  title: string
  onClose: () => void
  children: React.ReactNode
}) {
  return (
    <>
      <div className="shade open" onClick={onClose} />
      <div className="drawerPanel box">
        <div className="boxhead">
          <h2>{title}</h2>
          <button type="button" className="icon" title="关闭" aria-label="关闭" onClick={onClose}>
            <Icon name="x" />
          </button>
        </div>
        <div className="dialogBody stack">{children}</div>
      </div>
    </>
  )
}
