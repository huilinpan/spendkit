"""探测一个 OpenAI 兼容端点：key 是否可用、模型名是否正确。

    $env:PROBE_KEY="..."; $env:PROBE_BASE="https://open.bigmodel.cn/api/paas/v4"; $env:PROBE_MODEL="glm-4-flash"
    python eval/probe_model.py

只发一次最小请求，打印状态与回复前 80 字。
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

try:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
except Exception:  # noqa: BLE001
    pass


def main() -> int:
    key = os.environ.get("PROBE_KEY", "")
    base = (os.environ.get("PROBE_BASE") or "https://open.bigmodel.cn/api/paas/v4").rstrip("/")
    model = os.environ.get("PROBE_MODEL") or "glm-4-flash"
    if not key:
        print("缺少 PROBE_KEY")
        return 2

    payload = {"model": model, "messages": [{"role": "user", "content": "只回复两个字：可用"}], "max_tokens": 16}
    request = urllib.request.Request(
        f"{base}/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as resp:  # noqa: S310
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        print(f"HTTP {exc.code}: {body[:300]}")
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"请求失败：{type(exc).__name__}: {exc}")
        return 1

    message = data.get("choices", [{}])[0].get("message", {})
    print(f"OK  model={data.get('model')}  usage={data.get('usage')}")
    print(f"reply: {(message.get('content') or '')[:80]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
