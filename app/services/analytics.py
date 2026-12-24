"""从一次只读扫描生成完整窗口的趋势、流向与性能数据。"""

from __future__ import annotations

import json
import math
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from app.core.errors import GatewayError
from app.services.usage import _percentiles


def _attempts(raw: str | None) -> list[dict[str, Any]]:
    if not raw:
        return []
    try:
        meta = json.loads(raw)
    except ValueError:
        return []
    items = meta.get("attempts") if isinstance(meta, dict) else None
    if not isinstance(items, list):
        return []
    if not all(
        isinstance(a, dict) and isinstance(a.get("provider"), str) and isinstance(a.get("result"), str)
        for a in items
    ):
        return []
    return items


def analytics(database: str, since: str, until: str, bucket_hours: int) -> dict[str, Any]:
    start = datetime.fromisoformat(since)
    step = timedelta(hours=bucket_hours)
    count = math.ceil((datetime.fromisoformat(until) - start) / step)
    if not 1 <= count <= 744:
        raise GatewayError("时间范围须包含 1 到 744 个时间桶", status_code=422)
    buckets: list[dict[str, Any]] = [
        {"ts": (start + i * step).isoformat(), "requests": 0, "tokens": 0, "cost": 0.0} for i in range(count)
    ]
    flows: Counter[tuple[str, str, str | None]] = Counter()
    providers: dict[str, Counter[str]] = defaultdict(Counter)
    latency: list[float] = []
    ttft: list[float] = []
    traced = generated = switched = 0
    generation_ms = 0.0
    # 由 FastAPI 线程池执行，迭代游标以免把每条原始记录同时载入内存。
    with closing(sqlite3.connect(Path(database).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            """SELECT created_at, api_key_hash, requested_model, provider, input_tokens, output_tokens,
                      cost_usd, latency_ms, first_token_ms, status, stream, metadata_json
                 FROM usage_events WHERE created_at >= ? AND created_at < ?""",
            (since, until),
        )
        for row in rows:
            index = (datetime.fromisoformat(row["created_at"]) - start) // step
            bucket = buckets[index]
            bucket["requests"] += 1
            bucket["tokens"] += (row["input_tokens"] or 0) + (row["output_tokens"] or 0)
            bucket["cost"] += row["cost_usd"] or 0
            flows[row["api_key_hash"], row["requested_model"], row["provider"]] += 1
            elapsed, first = row["latency_ms"], row["first_token_ms"]
            if elapsed is not None:
                latency.append(elapsed)
            if row["stream"] and first is not None:
                ttft.append(first)
                if row["status"] == "success" and row["output_tokens"] and elapsed and elapsed > first:
                    generation_ms += elapsed - first
                    generated += row["output_tokens"]
            attempts = _attempts(row["metadata_json"])
            if not attempts:
                continue
            traced += 1
            changed = False
            for i, attempt in enumerate(attempts):
                stats = providers[attempt["provider"]]
                stats["attempts"] += 1
                if attempt["result"] in ("success", "timeout"):
                    stats[attempt["result"]] += 1
                if i + 1 < len(attempts) and attempts[i + 1]["provider"] != attempt["provider"]:
                    stats["switches"] += 1
                    changed = True
            switched += int(changed)
    for bucket in buckets:
        bucket["cost"] = round(bucket["cost"], 10)
    return {
        "buckets": buckets,
        "flows": [
            {"api_key_hash": caller, "requested_model": model, "provider": provider, "requests": total}
            for (caller, model, provider), total in flows.most_common()
        ],
        "latency": _percentiles(latency),
        "ttft": _percentiles(ttft),
        "tokens_per_second": round(generated * 1000 / generation_ms, 2) if generation_ms else None,
        "traced": traced,
        "switched": switched,
        "providers": [
            {"name": name, **{key: stats[key] for key in ("attempts", "success", "timeout", "switches")}}
            for name, stats in sorted(providers.items())
        ],
    }
