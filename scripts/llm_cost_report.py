r"""llm_cost_report: 汇总 logs/llm_calls.jsonl，按 feature / model 出 token 与费用表。

用法（在仓库根目录）：
    .\.venv\Scripts\python.exe scripts\llm_cost_report.py
    .\.venv\Scripts\python.exe scripts\llm_cost_report.py --log logs\llm_calls.jsonl

记录来源：packages/agent_runtime/.../llm.py 的 log_llm_call 与
services/kb-qa/app/services/llm_call_log.py 的 log_llm_call，字段结构相同：
    ts, feature, model, prompt_tokens, completion_tokens, total_tokens,
    latency_ms, ok, error

价格单位：元 / 百万 token（2026-12-23 查）：
- DeepSeek-V3：硅基流动文档「批量推理」价格表实时推理列（输入 ¥2 / 输出 ¥8）
  https://docs.siliconflow.cn/cn/userguide/guides/batch
- Qwen2.5-7B-Instruct：硅基流动模型页 $0.05 / $0.05（约 ¥0.36，按 7.2 折算）
  https://www.siliconflow.com/models/qwen2-5-7b-instruct
价格会变，以官网实际计费为准。未登记价格的模型只统计 token，费用列输出 "-"。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

# 脚本可在仓库根直接运行（可编辑安装的 agent_runtime 可用）；
# 追加源码路径兜底，避免干净环境找不到包。
_SRC = Path(__file__).resolve().parents[1] / "packages" / "agent_runtime" / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from agent_runtime.costs import (  # noqa: E402
    MODEL_PRICE as PRICE,
    build_report,
    estimate_cost as _cost,
    load_records,
    render_table,
    summarize,
)

DEFAULT_LOG = Path(__file__).resolve().parents[1] / "logs" / "llm_calls.jsonl"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LLM 调用成本报表")
    parser.add_argument("--log", default=str(DEFAULT_LOG), help="llm_calls.jsonl 路径")
    parser.add_argument("--out", default="", help="可选：把 Markdown 报表写到这个文件")
    args = parser.parse_args(argv)
    report = build_report(Path(args.log))
    print(report)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(report, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())