"""Command-line entry point for the first business Agent."""
import argparse
import asyncio
import json
from dataclasses import asdict
from pathlib import Path

from .agent import answer
from .config import get_env


def _read_optional(path: str | None) -> str:
    if not path:
        return ""
    return Path(path).read_text(encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the interview Agent")
    parser.add_argument("question", help="Question to answer")
    parser.add_argument("--token", default=get_env("KB_QA_TOKEN"),
                        help="kb-qa JWT; defaults to KB_QA_TOKEN")
    parser.add_argument("--base-url", default=get_env("KB_QA_BASE_URL"),
                        help="kb-qa base URL; defaults to KB_QA_BASE_URL")
    parser.add_argument("--top-k", type=int, default=3)
    parser.add_argument("--mode", choices=["qa", "mock"], default="qa")
    parser.add_argument("--role", default="")
    parser.add_argument("--resume-file", default="")
    parser.add_argument("--jd-file", default="")
    args = parser.parse_args()

    if not args.token:
        parser.error("缺少 KB_QA_TOKEN，请通过 --token 或环境变量传入用户 JWT")

    result = asyncio.run(answer(
        args.question,
        args.token,
        base_url=args.base_url,
        top_k=args.top_k,
        mode=args.mode,
        role=args.role,
        resume=_read_optional(args.resume_file),
        job_description=_read_optional(args.jd_file),
    ))
    print(json.dumps(asdict(result), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()