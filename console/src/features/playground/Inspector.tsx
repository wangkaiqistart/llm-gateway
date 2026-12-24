import { useEffect, useState } from 'react'
import { DrawerShell } from '../../components/basics'

const tabs = ['请求 JSON', '原始响应', 'cURL', 'Python', 'Java'] as const
type Tab = (typeof tabs)[number]

export function example(tab: Tab, request: string, raw: string) {
  const url = location.origin + '/v1/chat/completions'
  const literal = JSON.stringify(request)
  if (tab === '请求 JSON') return JSON.stringify(JSON.parse(request), null, 2)
  if (tab === '原始响应') return raw || '没有收到响应正文'
  if (tab === 'cURL')
    return `curl -N '${url}' \\
  -H "Authorization: Bearer $GATEWAY_API_KEY" \\
  -H 'Content-Type: application/json' \\
  --data-raw '${request.replaceAll("'", "'\\''")}'`
  if (tab === 'Python')
    return `import os
import urllib.request

request = urllib.request.Request(
    "${url}",
    data=${literal}.encode("utf-8"),
    headers={
        "Authorization": "Bearer " + os.environ["GATEWAY_API_KEY"],
        "Content-Type": "application/json",
    },
)
with urllib.request.urlopen(request) as response:
    for line in response:
        print(line.decode("utf-8"), end="", flush=True)`
  return `import java.net.URI;
import java.net.http.*;

class GatewayDemo {
    public static void main(String[] args) throws Exception {
        var request = HttpRequest.newBuilder(URI.create("${url}"))
            .header("Authorization", "Bearer " + System.getenv("GATEWAY_API_KEY"))
            .header("Content-Type", "application/json")
            .POST(HttpRequest.BodyPublishers.ofString(${literal}))
            .build();
        var response = HttpClient.newHttpClient().send(request,
            HttpResponse.BodyHandlers.ofLines());
        try (var lines = response.body()) {
            lines.forEach(System.out::println);
        }
    }
}`
}

export function Inspector({ request, raw = '', close }: { request: string; raw?: string; close: () => void }) {
  const [tab, setTab] = useState<Tab>('请求 JSON')
  const [status, setStatus] = useState('')
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key === 'Escape') close()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [close])
  const code = example(tab, request, raw)
  return (
    <DrawerShell title="请求与响应" onClose={close}>
      <div className="row wrap" style={{ paddingTop: 16 }}>
        {tabs.map((t) => (
          <button
            key={t}
            className={'btn ' + (tab === t ? 'primary' : '')}
            onClick={() => {
              setTab(t)
              setStatus('')
            }}
          >
            {t}
          </button>
        ))}
      </div>
      <small>示例读取环境变量 GATEWAY_API_KEY。复制前请检查对话和模板变量。</small>
      <pre className="rawContent">{code}</pre>
      <div className="row">
        <button
          className="btn"
          onClick={async () => {
            try {
              await navigator.clipboard.writeText(code)
              setStatus('已复制')
            } catch {
              setStatus('请选中上方内容手动复制')
            }
          }}
        >
          复制 {tab}
        </button>
        <small role="status">{status}</small>
      </div>
    </DrawerShell>
  )
}
