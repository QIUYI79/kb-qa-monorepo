from agent_runtime.verifier import verify


def test_accepts_valid_citation():
    verdict = verify("answer [1]", [1], [], n_chunks=1, hits=1)
    assert verdict.action == "accept"


def test_retries_missing_citation():
    verdict = verify("answer", [], [], n_chunks=1, hits=1)
    assert verdict.action == "retry"


def test_refuses_empty_retrieval():
    verdict = verify("answer [1]", [1], [], n_chunks=0, hits=0)
    assert verdict.action == "refuse"