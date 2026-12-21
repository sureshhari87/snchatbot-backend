"""Privacy contract for provider requests without application-state storage."""

import json

import main


def test_openai_responses_explicitly_disables_storage(monkeypatch):
    monkeypatch.setattr(main, "LLM_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setattr(main, "LLM_MODEL", "gpt-6-astra")
    payload = main.build_llm_prompt("Synthetic jewellery question", [], [], {}, "fallback")
    assert main.llm_endpoint_url() == "https://api.openai.com/v1/responses"
    assert payload["store"] is False
    assert json.loads(payload["input"])["customer_message"] == "Synthetic jewellery question"
    assert payload["reasoning"] == {"effort": "low"}


def test_compatible_chat_completion_contract_unchanged(monkeypatch):
    monkeypatch.setattr(main, "LLM_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setattr(main, "LLM_MODEL", "synthetic-model")
    payload = main.build_llm_prompt("Synthetic question", [], [], {}, "fallback")
    assert main.llm_endpoint_url() == "https://example.invalid/v1/chat/completions"
    assert "store" not in payload
    assert payload["messages"][0]["role"] == "system"
