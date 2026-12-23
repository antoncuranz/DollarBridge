import json
from functools import partial
from typing import Any

import httpx2
import pytest
from openai import OpenAI

from config import config
from statement_match.adapter.llm_client import LlmProviderError, StatementMatchLlmClient
from statement_match.business.statement_match_service import RawStatementMatchResult

RESULT = {
    "transaction_id": 1, "matched": True, "amount_eur": 1144, "confidence": 0.9, "statement_excerpt": None, "reason": "ok",
}


@pytest.fixture
def openai_api(monkeypatch):
    """Answers requests of the real SDK locally and records them."""
    requests: list[httpx2.Request] = []
    message: dict[str, Any] = {"role": "assistant", "content": json.dumps({"results": [RESULT]})}

    def handle(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(200, json={
            "id": "1", "object": "chat.completion", "created": 0, "model": "test-model",
            "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
        })

    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.setattr(config, "statement_match_model", "test-model")
    monkeypatch.setattr(config, "statement_match_api_key", "test-key")
    monkeypatch.setattr(config, "statement_match_base_url", None)
    monkeypatch.setattr(
        "statement_match.adapter.llm_client.OpenAI",
        partial(OpenAI, http_client=httpx2.Client(transport=httpx2.MockTransport(handle))),
    )
    return requests, message


def test_request_is_valid_for_openai_reasoning_models(openai_api):
    requests, _ = openai_api

    result = StatementMatchLlmClient().match_statement("prompt")

    assert result == {"results": [RESULT]}
    assert str(requests[0].url) == "https://api.openai.com/v1/chat/completions"
    body = json.loads(requests[0].content)
    assert set(body) == {
        "model", "messages", "reasoning_effort", "max_completion_tokens", "store", "response_format",
    }
    assert body["model"] == "test-model"
    assert body["store"] is False


def test_response_schema_matches_expected_result(openai_api):
    requests, _ = openai_api
    StatementMatchLlmClient().match_statement("prompt")

    schema = json.loads(requests[0].content)["response_format"]["json_schema"]
    item = schema["schema"]["properties"]["results"]["items"]

    assert schema["strict"] is True
    assert set(item["properties"]) == set(item["required"]) == set(RawStatementMatchResult.model_fields)


@pytest.mark.parametrize("message", [{"content": None, "refusal": "No"}, {"content": '{"results": ['}])
def test_refused_or_truncated_response_raises(openai_api, message):
    openai_api[1].update(message)

    with pytest.raises(LlmProviderError):
        StatementMatchLlmClient().match_statement("prompt")
