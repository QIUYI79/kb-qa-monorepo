"""第六章：真实提问样本集校验（模拟真实口吻整理，不是线上用户数据）。"""
import json
from pathlib import Path

DATASET = Path(__file__).resolve().parents[1] / "datasets" / "real_questions_v1.jsonl"
ALLOWED_HANDLING = {"clarify", "answer", "refuse", "mock", "security_block", "calc"}
REQUIRED_TYPES = {"vague", "colloquial", "typo", "out_of_scope", "injection"}


def _load():
    rows = []
    for line in DATASET.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def test_real_questions_dataset_has_enough_labelled_samples():
    rows = _load()
    assert len(rows) >= 12
    assert len({r["id"] for r in rows}) == len(rows)
    for row in rows:
        assert row["question"].strip()
        assert row["type"].strip()
        assert row["expected_handling"] in ALLOWED_HANDLING
        assert row["notes"].strip()


def test_real_questions_dataset_covers_key_categories():
    rows = _load()
    assert REQUIRED_TYPES <= {r["type"] for r in rows}
    assert {"clarify", "answer", "refuse"} <= {r["expected_handling"] for r in rows}
    assert all("模拟真实口吻整理" in r["notes"] for r in rows)