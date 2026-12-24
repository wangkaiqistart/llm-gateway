/** 从模板内容解析 {{ var }} 占位变量名（去重、保序） */
export function extractVariables(content: string): string[] {
  const names: string[] = []
  for (const m of content.matchAll(/\{\{\s*([\p{L}_][\p{L}\p{N}_]*)\s*\}\}/gu)) {
    const name = m[1]
    if (name && !names.includes(name)) names.push(name)
  }
  return names
}
