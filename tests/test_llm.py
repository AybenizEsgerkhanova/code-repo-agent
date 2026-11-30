from types import SimpleNamespace

import anthropic
import httpx
import openai
import pytest

from repo_agent.llm.anthropic_client import AnthropicClient, to_anthropic_messages
from repo_agent.llm.base import LLMError, ToolCall, ToolSpec
from repo_agent.llm.factory import build_llm, pricing_key, resolve
from repo_agent.llm.openai_compat import OpenAICompatClient, parse_arguments, to_openai_messages
from repo_agent.llm.retry import backoff_delay, call_with_retry, retry_after_seconds

REQ = httpx.Request("POST", "https://api.example.com")
TOOLS = [ToolSpec("read_file", "Read", {"type": "object", "properties": {}})]
CONV = [
    {"role": "user", "content": "hi"},
    {"role": "assistant", "text": "looking", "tool_calls": [ToolCall("t1", "read_file", {"path": "a"}),
                                                            ToolCall("t2", "read_file", {"path": "b"})]},
    {"role": "tool", "tool_call_id": "t1", "name": "read_file", "content": "A", "is_error": False},
    {"role": "tool", "tool_call_id": "t2", "name": "read_file", "content": "nope", "is_error": True},
]


def test_anthropic_conversion_merges_tool_results():
    out = to_anthropic_messages(CONV)
    assert [m["role"] for m in out] == ["user", "assistant", "user"]
    assert [b["type"] for b in out[1]["content"]] == ["text", "tool_use", "tool_use"]
    results = out[2]["content"]
    assert [r["tool_use_id"] for r in results] == ["t1", "t2"] and results[1]["is_error"] is True


def test_openai_conversion():
    out = to_openai_messages("SYS", CONV)
    assert out[0] == {"role": "system", "content": "SYS"}
    assert out[2]["tool_calls"][0]["function"]["name"] == "read_file"
    assert out[4]["content"].startswith("ERROR:")


class FakeMessages:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.payloads = []

    def create(self, **payload):
        self.payloads.append(payload)
        item = self.outcomes.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _claude_message():
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text="Let me look."),
                 SimpleNamespace(type="tool_use", id="tu_1", name="read_file", input={"path": "x.py"})],
        usage=SimpleNamespace(input_tokens=120, output_tokens=30), stop_reason="tool_use")


def test_claude_client_parses_response_and_retries_rate_limits():
    rate = anthropic.RateLimitError("slow down", response=httpx.Response(429, request=REQ), body=None)
    fake = FakeMessages([rate, _claude_message()])
    sleeps = []
    client = AnthropicClient("claude-sonnet-5-5", "key", client=SimpleNamespace(messages=fake),
                             sleep=sleeps.append)
    resp = client.complete("sys", CONV[:1], TOOLS, 256)
    assert resp.text == "Let me look." and resp.tool_calls[0].arguments == {"path": "x.py"}
    assert (resp.input_tokens, resp.output_tokens, resp.retries) == (120, 30, 1)
    assert len(sleeps) == 1 and fake.payloads[0]["system"] == "sys"


def test_claude_client_does_not_retry_bad_requests():
    bad = anthropic.BadRequestError("bad", response=httpx.Response(400, request=REQ), body=None)
    client = AnthropicClient("m", "key", client=SimpleNamespace(messages=FakeMessages([bad])), sleep=lambda s: None)
    with pytest.raises(LLMError, match="BadRequestError"):
        client.complete("sys", CONV[:1], TOOLS, 256)


def test_claude_client_gives_up_after_max_retries():
    errs = [anthropic.InternalServerError("boom", response=httpx.Response(500, request=REQ), body=None)] * 3
    client = AnthropicClient("m", "key", max_retries=2, client=SimpleNamespace(messages=FakeMessages(errs)),
                             sleep=lambda s: None)
    with pytest.raises(LLMError):
        client.complete("sys", CONV[:1], TOOLS, 256)


def test_openai_compat_client_handles_bad_json_and_think_tags():
    msg = SimpleNamespace(content="<think>hmm</think>Answer", tool_calls=[
        SimpleNamespace(id="c1", function=SimpleNamespace(name="read_file", arguments="{not json"))])
    resp_obj = SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason="tool_calls")],
                               usage=SimpleNamespace(prompt_tokens=50, completion_tokens=10))
    fake = SimpleNamespace(chat=SimpleNamespace(completions=FakeMessages([resp_obj])))
    client = OpenAICompatClient("qwen/qwen3.6-27b", "k", "http://x", client=fake, sleep=lambda s: None)
    resp = client.complete("sys", CONV[:1], TOOLS, 256)
    assert resp.text == "Answer" and resp.tool_calls[0].parse_error
    assert resp.input_tokens == 50


def test_openai_retry_on_rate_limit():
    rate = openai.RateLimitError("slow", response=httpx.Response(429, request=REQ, headers={"retry-after": "0"}), body=None)
    msg = SimpleNamespace(content="ok", tool_calls=None)
    ok = SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason="stop")],
                         usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1))
    fake = SimpleNamespace(chat=SimpleNamespace(completions=FakeMessages([rate, ok])))
    client = OpenAICompatClient("m", "k", "http://x", client=fake, sleep=lambda s: None)
    assert client.complete("s", CONV[:1], TOOLS, 10).retries == 1


def test_retry_helpers():
    assert 0 <= backoff_delay(10, base=1, cap=5) <= 5
    exc = SimpleNamespace(response=SimpleNamespace(headers={"retry-after": "2"}))
    assert retry_after_seconds(exc) == 2.0
    with pytest.raises(ValueError):
        call_with_retry(lambda: (_ for _ in ()).throw(ValueError()), lambda e: False, 3, sleep=lambda s: None)
    assert parse_arguments('{"a": 1}') == ({"a": 1}, None)
    assert parse_arguments("[1]")[1]


def test_factory(settings):
    assert resolve("qwen") == "groq:qwen/qwen3.6-27b" and pricing_key("qwen") == "qwen/qwen3.6-27b"
    with pytest.raises(LLMError, match="ANTHROPIC_API_KEY"):
        build_llm("sonnet", settings)
    with pytest.raises(LLMError, match="GROQ_API_KEY"):
        build_llm("qwen", settings)
    with pytest.raises(LLMError, match="Unknown model"):
        build_llm("gpt-99", settings)
    from dataclasses import replace
    s = replace(settings, anthropic_api_key="sk-test", groq_api_key="gsk-test")
    assert build_llm("haiku", s).model == "claude-haiku-5-5"
    assert build_llm("qwen", s).model == "qwen/qwen3.6-27b"
