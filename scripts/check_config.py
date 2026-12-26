r"""配置预检：检查根 .env（interview_agent）与 services/kb-qa/.env（kb-qa）。

用法：
    .\.venv\Scripts\python.exe scripts\check_config.py
    .\.venv\Scripts\python.exe scripts\check_config.py --service agent --json

退出码：0 = 通过（可带 warning），1 = 有缺失/非法配置。
校验逻辑与 FastAPI 启动校验共用同一份实现；输出只含变量名与修复建议，不打印值。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AGENT_SRC = ROOT / "packages" / "agent_runtime" / "src"
KBQA_ROOT = ROOT / "services" / "kb-qa"


def _agent_report() -> dict:
    if str(AGENT_SRC) not in sys.path:
        sys.path.insert(0, str(AGENT_SRC))
    from agent_runtime.config import validate_agent_config

    return validate_agent_config().as_dict()


def _kbqa_report() -> dict:
    if str(KBQA_ROOT) not in sys.path:
        sys.path.insert(0, str(KBQA_ROOT))
    from app.config import validate_kbqa_config

    return validate_kbqa_config().as_dict()


def _render(report: dict) -> str:
    lines = [f"[{report['service']}] 配置校验{'通过' if report['ok'] else '失败'}"]
    for item in report.get("errors", []):
        lines.append(f"ERROR {item['name']}: {item['message']}")
    for item in report.get("warnings", []):
        lines.append(f"WARN  {item['name']}: {item['message']}")
    return "\n".join(lines)


def _all_reports(as_json: bool) -> int:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    reports: list[dict] = []
    for service in ("agent", "kbqa"):
        proc = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()),
             "--service", service, "--json"],
            capture_output=True, text=True, encoding="utf-8", env=env,
        )
        if proc.returncode not in (0, 1) or not proc.stdout.strip():
            print(proc.stderr.strip() or f"{service} 配置预检失败", file=sys.stderr)
            return proc.returncode if proc.returncode not in (0, 1) else 1
        reports.append(json.loads(proc.stdout))
    ok = all(report["ok"] for report in reports)
    if as_json:
        print(json.dumps({"ok": ok, "reports": reports}, ensure_ascii=False, indent=2))
    else:
        print("\n".join(_render(report) for report in reports))
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="配置预检（不打印配置值）")
    parser.add_argument("--service", choices=["all", "agent", "kbqa"], default="all")
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)

    if args.service == "all":
        return _all_reports(args.as_json)

    report = _agent_report() if args.service == "agent" else _kbqa_report()
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(_render(report))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())