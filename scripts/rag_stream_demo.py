"""第九章节：手工演示 kb-qa API 层真实 SSE token 流式并记录首字延迟。

用法：
    python scripts/rag_stream_demo.py --question "CORS 是什么"
    python scripts/rag_stream_demo.py --token "$env:KB_QA_TOKEN" --question "CORS"

默认先登录 alice（密码环境变量 KB_TEST_PASSWORD，默认 123456）拿 JWT，
再 POST /api/v1/rag/stream，逐 token 打印并输出 first_token_ms。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

import httpx


def _get_token(client: httpx.Client, base_url: str, args) -> str:
    token = args.token or os.getenv("KB_QA_TOKEN", "")
    if token:
        return token
    password = args.password or os.getenv("KB_TEST_PASSWORD", "123456")
    resp = client.post(
        f"{base_url}/api/auth/login",
        json={"username": args.username, "password": password},
    )
    if resp.status_code != 200:
        raise SystemExit(f"登录失败 HTTP {resp.status_code}: {resp.text[:200]}")
    return resp.json()["access_token"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url",
                        default=os.getenv("KB_API_BASE", "http://127.0.0.1:8000"))
    parser.add_argument("--token", default="")
    parser.add_argument("--username", default="alice")
    parser.add_argument("--password", default="")
    parser.add_argument("--question", default="CORS 是什么")
    parser.add_argument("--top-k", type=int, default=3)
    args = parser.parse_args()
    base_url = args.base_url.rstrip("/")

    with httpx.Client(timeout=60.0) as client:
        token = _get_token(client, base_url, args)
        headers = {"Authorization": f"Bearer {token}"}
        payload = {"question": args.question, "top_k": args.top_k}
        t0 = time.perf_counter()
        first_token_ms = None
        done_payload = {}
        events = []
        print(f"POST {base_url}/api/v1/rag/stream question={args.question!r}")
        with client.stream("POST", f"{base_url}/api/v1/rag/stream",
                           headers=headers, json=payload) as resp:
            if resp.status_code != 200:
                resp.read()
                print(f"HTTP {resp.status_code}: {resp.text[:300]}", file=sys.stderr)
                return 1
            print("content-type:", resp.headers.get("content-type"))
            event = ""
            data_lines: list[str] = []
            for line in resp.iter_lines():
                if line == "":
                    if data_lines:
                        name = event or "message"
                        data = json.loads("\n".join(data_lines))
                        events.append(name)
                        if name == "token":
                            if first_token_ms is None:
                                first_token_ms = round(
                                    (time.perf_counter() - t0) * 1000, 1)
                            sys.stdout.write(data.get("text", ""))
                            sys.stdout.flush()
                        elif name == "done":
                            done_payload = data
                            print()
                        elif name == "error":
                            print(f"\n[error] {data.get('message')}")
                    event = ""
                    data_lines = []
                    continue
                if line.startswith("event:"):
                    event = line[len("event:"):].strip()
                elif line.startswith("data:"):
                    data_lines.append(line[len("data:"):].lstrip())
        total_ms = round((time.perf_counter() - t0) * 1000, 1)
        print(f"events={events}")
        print(f"local_first_token_ms={first_token_ms}")
        print(f"server_first_token_ms={done_payload.get('first_token_ms')}")
        print(f"total_ms={total_ms}")
        print(f"citations={done_payload.get('citations')} "
              f"bad_citations={done_payload.get('bad_citations')}")
        return 0 if done_payload else 1


if __name__ == "__main__":
    raise SystemExit(main())