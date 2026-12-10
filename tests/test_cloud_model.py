"""Consumer-visible boundaries of the hosted Groq adapter and provider selection.

Every case runs against an in-process ``httpx.MockTransport``, exactly as the
local model and role cases already do: no sockets, no real provider, no real
credential and no token spend. Nothing here needs, reads or asserts a genuine
API key, and nothing here is evidence that live Groq inference works -- what is
under test is admission, translation, accounting and refusal.

The credential tests write their own throwaway files under ``tmp_path``. The
value in ``KEY`` is a syntactically valid placeholder that was never issued by
any provider.
"""

from __future__ import annotations

import asyncio
import json
import os
from dataclasses import asdict

import httpx
import pytest

pytest.importorskip("pydantic_ai")

from oryveta_engine import coding_runtime, evolve_child as child  # noqa: E402
from oryveta_engine.cloud_model import (  # noqa: E402
    GROQ_KEY_FILE_ENV, GroqToolModel, build_model, openai_messages, read_api_key,
    required_credential_reference, validate_strict_schema,
)
from oryveta_engine.coding_config import parse_spec  # noqa: E402
from oryveta_engine.coding_contract import (  # noqa: E402
    GROQ_ORIGIN, CodingError, GroqModelSpec, canonical_json,
)
from oryveta_engine.coding_model import prompt_bound  # noqa: E402
from oryveta_engine.evolve_agents import LedgerModel, RoleBudget, role_call  # noqa: E402
from oryveta_engine.evolve_contract import ReviewProposal  # noqa: E402
from oryveta_engine.evolve_runtime import EvolveRuntimeWorker  # noqa: E402

from test_coding_runtime import PROGRAM, write_zip  # noqa: E402
from test_evolve_execution import stage_request  # noqa: E402
from test_evolve_runtime import PROJECT, StubClient, StubStore  # noqa: E402

MODEL = "openai/gpt-oss-20b"
LARGER_MODEL = "openai/gpt-oss-120b"
# A placeholder of the right shape. It is not a real credential.
KEY = "gsk_" + "0a1b2c3d4e5f" * 4
GOAL = "Extend make_str to accept a memoryview while preserving existing behavior."

TOOLS = [
    {"type": "function",
     "function": {"name": "read_file", "description": "Read an allowlisted source file",
                  "parameters": {"type": "object", "required": ["path"],
                                 "properties": {"path": {"type": "string"}},
                                 "additionalProperties": False}}},
    {"type": "function",
     "function": {"name": "search",
                  "parameters": {"type": "object", "required": ["query"],
                                 "properties": {"query": {"type": "string"}},
                                 "additionalProperties": False}}},
]
MESSAGES = [{"role": "system", "content": "Repair the snapshot with the offered tools."},
            {"role": "user", "content": "The reproducer prints 3 instead of 4."}]

ROLE_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["verdict"],
               "properties": {"verdict": {"type": "string"}}}

REVIEW_ANSWER = {"verdict": "pass", "summary": "The record is supported by the cited evidence.",
                 "evidence_ids": ["stage:requirements"], "findings": []}
REQUIREMENTS_ANSWER = {"acceptance_criteria": ["A memoryview decodes as its bytes"],
                       "constraints": ["Only src/click/utils.py may change"]}
LESSON_ANSWER = {"lessons": []}
DECISION_ANSWER = {"decisions": []}


# -- the in-process provider ----------------------------------------------


def catalogue(*, model: str = MODEL, active: bool = True, window: int = 131072) -> dict:
    served = {"id": model, "object": "model", "created": 1, "owned_by": "openai",
              "active": active, "context_window": window}
    return {"object": "list",
            "data": [{"id": "meta/other", "object": "model", "active": True}, served]}


def completion(*, content: str = "done", calls=None, usage=None, finish: str = "stop",
               model: str = MODEL, message=None, choices=None, **extra) -> dict:
    answer = {"role": "assistant", "content": content}
    if calls is not None:
        answer["tool_calls"] = calls
    if message:
        answer.update(message)
    body = {
        "id": "chatcmpl-1", "object": "chat.completion", "created": 1, "model": model,
        "choices": choices if choices is not None else [
            {"index": 0, "message": answer, "logprobs": None, "finish_reason": finish}],
        "usage": {"prompt_tokens": 120, "completion_tokens": 40, "total_tokens": 160}
        if usage is None else usage,
        "system_fingerprint": "fp_1",
    }
    body.update(extra)
    return body


class FakeGroq:
    """A deterministic in-process provider that records what it was actually sent."""

    def __init__(self, *, bodies=None, catalogue_body=None, status: int = 200,
                 raw: bytes | None = None, router=None):
        self.bodies = list(bodies) if bodies else [completion()]
        self.catalogue_body = catalogue() if catalogue_body is None else catalogue_body
        self.status = status
        self.raw = raw
        self.router = router
        self.requests: list[httpx.Request] = []
        self.chats: list[dict] = []
        self.transport = httpx.MockTransport(self._handle)

    def model(self, spec, **_options):
        """The seam a controller constructs its pinned model through."""
        return build_model(spec, transport=self.transport)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == "/openai/v1/models":
            if self.status != 200:
                return httpx.Response(self.status, json={"error": "undisclosed upstream detail"})
            return httpx.Response(200, json=self.catalogue_body)
        if request.url.path != "/openai/v1/chat/completions":
            raise AssertionError(f"the adapter must never call {request.url}")
        payload = json.loads(request.content)
        self.chats.append(payload)
        if self.raw is not None:
            return httpx.Response(200, content=self.raw)
        if self.status != 200:
            return httpx.Response(self.status, json={"error": "undisclosed upstream detail"})
        if self.router is not None:
            return httpx.Response(200, json=self.router(payload))
        return httpx.Response(200, json=self.bodies[0] if len(self.bodies) == 1
                              else self.bodies.pop(0))


def role_router(payload: dict) -> dict:
    """Answer each role in the shape the request's own schema asks for."""
    schema = payload["response_format"]["json_schema"]["schema"]
    fields = frozenset(schema["properties"])
    for answer in (REVIEW_ANSWER, REQUIREMENTS_ANSWER, LESSON_ANSWER, DECISION_ANSWER):
        if fields == frozenset(answer):
            return completion(content=json.dumps(answer), model=payload["model"])
    raise AssertionError(f"no scripted answer for the role asking for {sorted(fields)}")


def key_file(tmp_path, *, name: str = "groq.key", content: str = KEY, mode: int = 0o600):
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    path.chmod(mode)
    return path


@pytest.fixture
def credential(tmp_path, monkeypatch):
    """One owner-private placeholder credential, reachable only by reference."""
    path = key_file(tmp_path)
    monkeypatch.setenv(GROQ_KEY_FILE_ENV, str(path))
    return path


def hosted(fake: FakeGroq, *, spec: GroqModelSpec | None = None,
           api_key: str | None = KEY) -> GroqToolModel:
    return GroqToolModel(spec or GroqModelSpec(MODEL), transport=fake.transport,
                         api_key=api_key)


def turn(model: GroqToolModel, *, tools=(), schema=None, messages=None, output_tokens=2048):
    return asyncio.run(model.turn(list(messages or MESSAGES), list(tools),
                                  max_output_tokens=output_tokens, timeout_seconds=30,
                                  output_schema=schema))


def groq_payload(data: dict, *, model: str = MODEL, **fields) -> dict:
    section = {"provider": "groq", "name": model, "context_tokens": 32768,
               "output_tokens": 2048}
    section.update(fields)
    return {**data, "model": section}


# -- the credential ------------------------------------------------------


def test_a_hosted_model_with_no_configured_credential_is_refused_before_any_request(monkeypatch):
    monkeypatch.delenv(GROQ_KEY_FILE_ENV, raising=False)
    fake = FakeGroq()
    with pytest.raises(CodingError) as refused:
        GroqToolModel(GroqModelSpec(MODEL), transport=fake.transport)
    assert refused.value.code == "model_credentials"
    assert fake.requests == []


@pytest.mark.parametrize("kind", ["absent", "symlink", "group_readable", "world_readable",
                                  "directory", "oversized", "not_a_key", "empty", "binary"])
def test_a_credential_file_that_is_not_bounded_owner_private_and_regular_is_refused(
        tmp_path, monkeypatch, kind):
    path = tmp_path / "groq.key"
    if kind == "absent":
        pass
    elif kind == "symlink":
        key_file(tmp_path, name="real.key")
        path.symlink_to(tmp_path / "real.key")
    elif kind == "group_readable":
        path = key_file(tmp_path, mode=0o640)
    elif kind == "world_readable":
        path = key_file(tmp_path, mode=0o604)
    elif kind == "directory":
        path.mkdir()
    elif kind == "oversized":
        path = key_file(tmp_path, content="k" * 4096)
    elif kind == "not_a_key":
        path = key_file(tmp_path, content="not a provider key")
    elif kind == "empty":
        path = key_file(tmp_path, content="")
    else:
        path.write_bytes(b"\x80\x81" * 32)
        path.chmod(0o600)
    monkeypatch.setenv(GROQ_KEY_FILE_ENV, str(path))
    with pytest.raises(CodingError) as refused:
        read_api_key()
    assert refused.value.code == "model_credentials"


@pytest.mark.parametrize("reference", ["", "relative/groq.key", "/tmp/with\nnewline"])
def test_a_credential_reference_that_is_not_an_absolute_clean_path_is_refused(
        monkeypatch, reference):
    monkeypatch.setenv(GROQ_KEY_FILE_ENV, reference)
    with pytest.raises(CodingError) as refused:
        read_api_key()
    assert refused.value.code == "model_credentials"


def test_a_credential_reaches_the_request_header_and_nothing_else(credential):
    fake = FakeGroq()
    model = GroqToolModel(GroqModelSpec(MODEL), transport=fake.transport)
    asyncio.run(model.verify())
    turn(model)
    assert [request.headers["authorization"] for request in fake.requests] == \
        [f"Bearer {KEY}"] * 2
    # Not in the pinned specification, the recorded identity, the serialized
    # configuration fingerprint source, or anything a request body carries.
    rendered = canonical_json([asdict(model.spec), asdict(model.identity), fake.chats,
                               str(credential)])
    assert KEY not in rendered
    assert str(credential) not in canonical_json([asdict(model.spec), asdict(model.identity)])


def test_a_credential_the_provider_rejects_is_a_refusal_that_echoes_nothing(credential):
    fake = FakeGroq(status=401)
    model = GroqToolModel(GroqModelSpec(MODEL), transport=fake.transport)
    with pytest.raises(CodingError) as refused:
        asyncio.run(model.verify())
    assert refused.value.code == "model_credentials"
    assert KEY not in str(refused.value)
    assert "undisclosed upstream detail" not in str(refused.value)


# -- the origin ----------------------------------------------------------


def test_every_request_goes_to_the_one_compiled_https_origin():
    fake = FakeGroq()
    model = hosted(fake)
    asyncio.run(model.verify())
    turn(model)
    assert [str(request.url) for request in fake.requests] == [
        f"{GROQ_ORIGIN}/models", f"{GROQ_ORIGIN}/chat/completions"]
    assert all(request.url.scheme == "https" for request in fake.requests)


def test_a_redirect_is_not_followed_and_is_reported_rather_than_obeyed():
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://elsewhere.example/v1/models"})

    model = GroqToolModel(GroqModelSpec(MODEL), transport=httpx.MockTransport(handle),
                          api_key=KEY)
    with pytest.raises(CodingError) as refused:
        asyncio.run(model.verify())
    assert refused.value.code == "model_unavailable"
    assert "302" in str(refused.value)


# -- the reviewed allowlist ----------------------------------------------


@pytest.mark.parametrize("name", ["openai/gpt-oss-safeguard-20b", "llama-3.3-70b-versatile",
                                  "qwen3:8b", ""])
def test_a_model_outside_the_reviewed_allowlist_is_refused(coding_spec_data, name):
    with pytest.raises(CodingError) as refused:
        parse_spec(groq_payload(coding_spec_data, model=name))
    assert refused.value.code == "invalid_config"
    with pytest.raises(CodingError):
        GroqToolModel(GroqModelSpec(name), api_key=KEY)


@pytest.mark.parametrize("field,value", [
    ("digest", "a" * 64),
    ("endpoint", "https://api.groq.com/openai/v1"),
    ("api_key", KEY),
    ("api_key_file", "/tmp/groq.key"),
])
def test_a_hosted_configuration_accepts_no_digest_endpoint_or_secret(coding_spec_data, field,
                                                                     value):
    with pytest.raises(CodingError) as refused:
        parse_spec(groq_payload(coding_spec_data, **{field: value}))
    assert refused.value.code == "invalid_config"


def test_a_hosted_identity_is_a_provider_binding_and_never_a_weight_digest(coding_spec_data):
    spec = parse_spec(groq_payload(coding_spec_data)).model
    assert isinstance(spec, GroqModelSpec)
    # No `digest` attribute exists at all, so nothing can read a remote binding
    # as installed weights.
    assert not hasattr(spec, "digest")
    identity = spec.identity()
    assert identity.provider == "groq"
    assert identity.kind == "provider_binding_sha256"
    assert identity.sha256 != GroqModelSpec(LARGER_MODEL).identity().sha256
    assert spec.binding() == {"binding_schema": 1, "provider": "groq", "origin": GROQ_ORIGIN,
                              "model": MODEL}


@pytest.mark.parametrize("catalogue_body", [
    catalogue(model=LARGER_MODEL),
    catalogue(active=False),
    {"object": "list", "data": []},
])
def test_the_catalogue_must_actually_offer_the_configured_model(catalogue_body):
    fake = FakeGroq(catalogue_body=catalogue_body)
    with pytest.raises(CodingError) as refused:
        asyncio.run(hosted(fake).verify())
    assert refused.value.code == "model_unavailable"


def test_a_served_window_smaller_than_the_configured_budget_is_refused():
    fake = FakeGroq(catalogue_body=catalogue(window=8192))
    with pytest.raises(CodingError) as refused:
        asyncio.run(hosted(fake).verify())
    assert refused.value.code == "invalid_config"


def test_verification_reports_the_tagged_binding_it_pinned_and_the_origin_it_used():
    fake = FakeGroq()
    observed = asyncio.run(hosted(fake).verify())
    assert observed == {"provider": "groq", "identity_kind": "provider_binding_sha256",
                        "name": MODEL, "identity_sha256": GroqModelSpec(MODEL).identity().sha256,
                        "origin": GROQ_ORIGIN, "context_window": 131072}


# -- unsafe provider output ----------------------------------------------


@pytest.mark.parametrize("body,code", [
    (completion(message={"reasoning": "private deliberation about the user"}),
     "provider_contract"),
    (completion(message={"reasoning_content": "private deliberation"}), "provider_contract"),
    (completion(content="", message={"refusal": "I cannot help with that"}),
     "provider_contract"),
    (completion(finish="length"), "provider_contract"),
    (completion(finish="content_filter"), "provider_contract"),
    (completion(finish="unknown_reason"), "provider_contract"),
    (completion(model=LARGER_MODEL), "model_changed"),
    (completion(choices=[]), "provider_contract"),
    (completion(message={"unexpected_field": "value"}), "provider_contract"),
    (completion(content="x" * 20000), "provider_contract"),
    (completion(content="   "), "provider_contract"),
    (completion(content="", finish="tool_calls"), "provider_contract"),
    (completion(message={"role": "system"}), "provider_contract"),
])
def test_unsafe_or_unusable_provider_output_is_refused_rather_than_used(body, code):
    fake = FakeGroq(bodies=[body])
    with pytest.raises(CodingError) as refused:
        turn(hosted(fake))
    assert refused.value.code == code


def test_a_response_that_is_not_bounded_unambiguous_json_is_refused():
    fake = FakeGroq(raw=b'{"model":"openai/gpt-oss-20b","model":"other"}')
    with pytest.raises(CodingError) as refused:
        turn(hosted(fake))
    assert refused.value.code == "provider_contract"


@pytest.mark.parametrize("calls", [
    [{"id": "call_1", "type": "function",
      "function": {"name": "delete_everything", "arguments": "{}"}}],
    [{"id": "call_1", "type": "function",
      "function": {"name": "read_file", "arguments": "not json"}}],
    [{"id": "call_1", "type": "function",
      "function": {"name": "read_file", "arguments": '["main.py"]'}}],
    [{"id": "call_1", "type": "function",
      "function": {"name": "read_file", "arguments": '{"path":"a","path":"b"}'}}],
    [{"id": "call_1", "type": "function",
      "function": {"name": "read_file", "arguments": "{}", "extra": 1}}],
    [{"id": "bad id", "type": "function",
      "function": {"name": "read_file", "arguments": "{}"}}],
    [{"id": "call_1", "type": "web_search",
      "function": {"name": "read_file", "arguments": "{}"}}],
])
def test_a_tool_call_that_was_not_offered_or_is_malformed_is_refused(calls):
    fake = FakeGroq(bodies=[completion(content="", calls=calls, finish="tool_calls")])
    with pytest.raises(CodingError) as refused:
        turn(hosted(fake), tools=TOOLS)
    assert refused.value.code == "provider_contract"


def test_an_offered_tool_call_is_parsed_into_the_controllers_own_call_record():
    fake = FakeGroq(bodies=[completion(content="", finish="tool_calls", calls=[
        {"id": "call_abc", "type": "function",
         "function": {"name": "read_file", "arguments": '{"path": "main.py"}'}}])])
    reply = turn(hosted(fake), tools=TOOLS)
    assert [(call.name, call.arguments) for call in reply.calls] == \
        [("read_file", {"path": "main.py"})]
    assert fake.chats[0]["tools"] == TOOLS
    assert fake.chats[0]["parallel_tool_calls"] is False
    assert "response_format" not in fake.chats[0]


# -- accounting ----------------------------------------------------------


@pytest.mark.parametrize("usage", [
    None,
    {},
    {"prompt_tokens": 120},
    {"prompt_tokens": 120, "completion_tokens": 4096, "total_tokens": 4216},
    {"prompt_tokens": 10 ** 9, "completion_tokens": 40, "total_tokens": 10 ** 9 + 40},
    {"prompt_tokens": 120, "completion_tokens": 40, "total_tokens": 99},
    {"prompt_tokens": 120, "completion_tokens": -1, "total_tokens": 119},
    {"prompt_tokens": 120.0, "completion_tokens": 40, "total_tokens": 160},
    {"prompt_tokens": 120, "completion_tokens": 40, "total_tokens": 160,
     "completion_tokens_details": {"reasoning_tokens": 500}},
    {"prompt_tokens": 120, "completion_tokens": 40, "total_tokens": 160,
     "completion_tokens_details": "many"},
])
def test_unaccountable_token_usage_is_refused(usage):
    body = completion()
    if usage is None:
        body.pop("usage")
    else:
        body["usage"] = usage
    fake = FakeGroq(bodies=[body])
    with pytest.raises(CodingError) as refused:
        turn(hosted(fake))
    assert refused.value.code == "provider_contract"


def test_reasoning_the_provider_charges_but_never_returns_is_still_settled():
    # The reasoning text is hidden, but the tokens it cost are inside
    # `completion_tokens`, so the ledger spends them like any other output.
    fake = FakeGroq(bodies=[completion(usage={
        "prompt_tokens": 120, "completion_tokens": 400, "total_tokens": 520,
        "completion_tokens_details": {"reasoning_tokens": 360}})])
    budget = RoleBudget(tokens=64000, role_calls=4)
    ledger = LedgerModel(hosted(fake), budget, role="executor", role_call=False)
    reply = asyncio.run(ledger.turn(list(MESSAGES), [], max_output_tokens=2048,
                                    timeout_seconds=30))
    assert (reply.input_tokens, reply.output_tokens) == (120, 400)
    assert budget.tokens_spent == 520
    assert fake.chats[0]["include_reasoning"] is False
    assert fake.chats[0]["reasoning_effort"] == "low"
    assert fake.chats[0]["max_completion_tokens"] == 2048
    assert fake.chats[0]["service_tier"] == "on_demand"
    assert "reasoning_format" not in fake.chats[0]


def test_an_output_limit_above_the_operators_budget_is_refused_before_a_request():
    fake = FakeGroq()
    with pytest.raises(CodingError) as refused:
        turn(hosted(fake, spec=GroqModelSpec(MODEL, 32768, 512)), output_tokens=2048)
    assert refused.value.code == "invalid_request"
    assert fake.requests == []


# -- quota, with no fallback ---------------------------------------------


@pytest.mark.parametrize("status,code", [
    (401, "model_credentials"), (403, "model_credentials"),
    (402, "model_quota"), (429, "model_quota"),
    (400, "provider_contract"), (404, "model_unavailable"),
    (500, "model_unavailable"), (503, "model_unavailable"),
])
def test_a_provider_refusal_is_a_durable_code_with_no_retry_and_no_other_provider(status, code):
    fake = FakeGroq(status=status)
    with pytest.raises(CodingError) as refused:
        turn(hosted(fake))
    assert refused.value.code == code
    # Exactly one attempt, and no loopback Ollama request was ever made: a
    # hosted run that cannot proceed fails instead of degrading to a local one.
    assert len(fake.requests) == 1
    assert all(request.url.host == "api.groq.com" for request in fake.requests)


def test_an_exhausted_quota_during_a_role_call_fails_the_role_without_a_fallback(credential):
    fake = FakeGroq(status=429)
    budget = RoleBudget(tokens=64000, role_calls=4)
    with pytest.raises(CodingError) as refused:
        asyncio.run(role_call(hosted(fake), budget, role="review_plan",
                              policy="Review the plan.",
                              sections=[("Plan", "Change one function.")],
                              output_type=ReviewProposal, timeout_seconds=30))
    assert refused.value.code == "model_quota"
    assert len(fake.chats) == 1


# -- tool history association --------------------------------------------


def native_history() -> list[dict]:
    """Two uses of the same tool, each answered, exactly as the loop builds it."""
    def call(name, arguments):
        return {"type": "function", "function": {"name": name, "arguments": arguments}}

    return [
        {"role": "system", "content": "Repair the snapshot."},
        {"role": "user", "content": "The reproducer fails."},
        {"role": "assistant", "content": "", "tool_calls": [call("read_file", {"path": "a.py"})]},
        {"role": "tool", "tool_name": "read_file", "content": '{"sha256":"aa"}'},
        {"role": "assistant", "content": "", "tool_calls": [call("search", {"query": "total"})]},
        {"role": "tool", "tool_name": "search", "content": '{"hits":1}'},
        {"role": "assistant", "content": "", "tool_calls": [call("read_file", {"path": "b.py"})]},
        {"role": "tool", "tool_name": "read_file", "content": '{"sha256":"bb"}'},
    ]


def test_each_tool_result_is_bound_to_the_call_that_actually_produced_it():
    wire = openai_messages(native_history())
    assert [message["role"] for message in wire] == [
        "system", "user", "assistant", "tool", "assistant", "tool", "assistant", "tool"]
    pairs = []
    for index, message in enumerate(wire):
        if message["role"] == "tool":
            call = wire[index - 1]["tool_calls"][0]
            pairs.append((call["function"]["name"], call["function"]["arguments"],
                          call["id"], message["tool_call_id"]))
    # The two `read_file` calls are distinct identifiers and each result answers
    # its own call, so a repeated tool name cannot be mismatched.
    assert [(name, arguments) for name, arguments, _, _ in pairs] == [
        ("read_file", '{"path":"a.py"}'), ("search", '{"query":"total"}'),
        ("read_file", '{"path":"b.py"}')]
    assert all(call_id == answered for _, _, call_id, answered in pairs)
    assert len({call_id for _, _, call_id, _ in pairs}) == 3
    # The provider refuses a named message, so a result carries only its id.
    assert all(set(message) == {"role", "tool_call_id", "content"}
               for message in wire if message["role"] == "tool")


@pytest.mark.parametrize("history", [
    # A result with no outstanding call.
    [{"role": "user", "content": "go"}, {"role": "tool", "tool_name": "read_file",
                                         "content": "{}"}],
    # A result that names a different tool than the call it follows.
    [{"role": "user", "content": "go"},
     {"role": "assistant", "content": "", "tool_calls": [
         {"type": "function", "function": {"name": "read_file", "arguments": {}}}]},
     {"role": "tool", "tool_name": "search", "content": "{}"}],
    # Two calls, one result.
    [{"role": "user", "content": "go"},
     {"role": "assistant", "content": "", "tool_calls": [
         {"type": "function", "function": {"name": "read_file", "arguments": {"path": "a"}}},
         {"type": "function", "function": {"name": "read_file", "arguments": {"path": "b"}}}]},
     {"role": "tool", "tool_name": "read_file", "content": "{}"}],
    # A call left unanswered before the next prompt.
    [{"role": "user", "content": "go"},
     {"role": "assistant", "content": "", "tool_calls": [
         {"type": "function", "function": {"name": "read_file", "arguments": {}}}]},
     {"role": "user", "content": "continue"}],
])
def test_a_tool_history_that_cannot_be_matched_is_refused_rather_than_guessed(history):
    with pytest.raises(CodingError) as refused:
        openai_messages(history)
    assert refused.value.code == "invalid_request"


def test_hosted_ledger_reserves_translated_tool_history_before_spending_tokens():
    fake = FakeGroq()
    history = native_history()
    output_tokens = 128
    budget = RoleBudget(tokens=prompt_bound(history, TOOLS) + output_tokens, role_calls=2)
    model = LedgerModel(hosted(fake), budget)
    with pytest.raises(CodingError) as refused:
        asyncio.run(model.turn(history, TOOLS, max_output_tokens=output_tokens,
                               timeout_seconds=30))
    assert refused.value.code == "token_budget"
    assert fake.requests == []
    assert budget.tokens_spent == 0




# -- structured role output ----------------------------------------------


def test_structured_output_and_native_tools_are_never_sent_in_one_request():
    fake = FakeGroq()
    with pytest.raises(CodingError) as refused:
        turn(hosted(fake), tools=TOOLS, schema=ROLE_SCHEMA)
    assert refused.value.code == "invalid_request"
    assert fake.requests == []


@pytest.mark.parametrize("schema", [
    {"type": "object", "required": ["verdict"],
     "properties": {"verdict": {"type": "string"}}},
    {"type": "object", "additionalProperties": False, "required": [],
     "properties": {"verdict": {"type": "string"}}},
    {"type": "object", "additionalProperties": True, "required": ["verdict"],
     "properties": {"verdict": {"type": "string"}}},
    {"type": "object", "additionalProperties": False, "required": ["nested"],
     "properties": {"nested": {"type": "object", "properties": {"a": {"type": "string"}},
                               "required": ["a"]}}},
    {"type": "object", "additionalProperties": False, "required": ["choice"],
     "properties": {"choice": {"oneOf": [{"type": "string"}, {"type": "null"}]}}},
    {"type": "string"},
    "not a schema",
])
def test_a_wire_schema_that_is_not_closed_and_fully_required_is_refused(schema):
    with pytest.raises(CodingError) as refused:
        validate_strict_schema(schema)
    assert refused.value.code == "invalid_request"




def test_schema_keyword_names_are_valid_output_properties():
    schema = {"type": "object", "additionalProperties": False, "required": ["if"],
              "properties": {"if": {"type": "string", "enum": ["accepted"]}}}
    fake = FakeGroq(bodies=[completion(content='{"if":"accepted"}')])
    reply = turn(hosted(fake), schema=schema)
    assert json.loads(reply.content) == {"if": "accepted"}


def test_a_typed_role_sends_a_strict_schema_and_still_validates_its_own_contract(credential):
    fake = FakeGroq(router=role_router)
    budget = RoleBudget(tokens=64000, role_calls=4)
    output = asyncio.run(role_call(
        hosted(fake), budget, role="review_requirements", policy="Review the requirements.",
        sections=[("Requirement", "Preserve invalid-input behavior.")],
        output_type=ReviewProposal, timeout_seconds=30))
    assert output.verdict == "pass"
    assert output.evidence_ids == ["stage:requirements"]
    schema = fake.chats[0]["response_format"]["json_schema"]["schema"]
    # The library's strict transformer closed every object and required every
    # property, so the adapter accepted it; a weakened schema would not pass.
    assert validate_strict_schema(schema) is schema
    assert fake.chats[0]["response_format"]["json_schema"]["strict"] is True
    assert "tools" not in fake.chats[0]


def test_a_role_answer_outside_its_typed_contract_is_refused_not_recorded(credential):
    def router(payload):
        return completion(content=json.dumps({"verdict": "approve_everything",
                                              "summary": "ok", "evidence_ids": [],
                                              "findings": []}),
                          model=payload["model"])

    fake = FakeGroq(router=router)
    budget = RoleBudget(tokens=64000, role_calls=4)
    with pytest.raises(CodingError) as refused:
        asyncio.run(role_call(hosted(fake), budget, role="review_plan",
                              policy="Review the plan.", sections=[("Plan", "One step.")],
                              output_type=ReviewProposal, timeout_seconds=30))
    assert refused.value.code == "role_output_invalid"




# -- provider selection through the existing controllers -----------------




def test_an_unknown_provider_tag_is_refused_rather_than_guessed(coding_spec_data):
    with pytest.raises(CodingError) as refused:
        parse_spec(groq_payload(coding_spec_data, provider="openai"))
    assert refused.value.code == "invalid_config"


def test_resolving_a_hosted_configuration_reads_no_credential_at_all(coding_spec_data,
                                                                     monkeypatch):
    monkeypatch.delenv(GROQ_KEY_FILE_ENV, raising=False)
    spec = parse_spec(groq_payload(coding_spec_data))
    # The model-free re-verification path resolves and fingerprints a hosted
    # configuration with no key present, because it constructs no model.
    assert spec.model.identity().kind == "provider_binding_sha256"
    assert len(spec.digest) == 64
    assert required_credential_reference(parse_spec(coding_spec_data).model) is None


def test_the_repair_controller_refuses_a_hosted_run_with_no_credential_and_exports_nothing(
        tmp_path, coding_spec_data, monkeypatch):
    monkeypatch.delenv(GROQ_KEY_FILE_ENV, raising=False)
    spec = parse_spec(groq_payload(coding_spec_data))
    # A real snapshot, so the run reaches model construction rather than
    # failing earlier on its inputs.
    source = write_zip(tmp_path / "source.zip", {"main.py": PROGRAM})
    output, run_root = tmp_path / "evidence", tmp_path / "runs"
    receipt = asyncio.run(coding_runtime.repair(spec, source, GOAL, output, run_root))
    assert receipt["error_code"] == "model_credentials"
    assert receipt["status"] == "failed"
    assert receipt["verification"] == "not_accepted"
    assert receipt["model_calls"] == 0 and receipt["tokens_observed"] == 0
    assert receipt["model_identity"]["kind"] == "provider_binding_sha256"
    assert not (output / "candidate.zip").exists()
    assert not (output / "verified.patch").exists()
    stored = json.loads((output / "receipt.json").read_text())
    assert stored["error_code"] == "model_credentials"
    assert "model_credentials" in json.dumps(stored)
    assert not any("127.0.0.1" in line for line in json.dumps(stored).splitlines())


def test_requirements_and_its_reviewer_use_the_pinned_hosted_provider(
        tmp_path, coding_spec_data, credential, monkeypatch):
    config = tmp_path / "operator.json"
    config.write_text(json.dumps(groq_payload(coding_spec_data)), encoding="utf-8")
    fake = FakeGroq(router=role_router)
    monkeypatch.setattr(child, "build_model", fake.model)
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    request = stage_request(config, tmp_path / "source.zip", tmp_path, evidence,
                            stage="requirements", goal=GOAL)
    result = asyncio.run(child.execute(request))
    assert result["status"] == "ok"
    assert result["artifact"]["acceptance_criteria"] == \
        REQUIREMENTS_ANSWER["acceptance_criteria"]
    assert result["review"]["verdict"] == "pass"
    # The recorded reviewer identity is the pinned binding, not a weight digest
    # and not anything the model named.
    assert result["reviewer_model"] == MODEL
    assert result["reviewer_digest"] == GroqModelSpec(MODEL).identity().sha256
    # The author role and its independent reviewer both went to the one origin,
    # and no local endpoint was contacted for either.
    assert len(fake.chats) == 2
    assert all(request.url.host == "api.groq.com" for request in fake.requests)


def test_the_diagnostic_failure_branch_runs_on_the_same_pinned_hosted_provider(
        tmp_path, coding_spec_data, credential, monkeypatch):
    config = tmp_path / "operator.json"
    config.write_text(json.dumps(groq_payload(coding_spec_data)), encoding="utf-8")
    fake = FakeGroq(router=role_router)
    monkeypatch.setattr(child, "build_model", fake.model)
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    request = stage_request(config, tmp_path / "source.zip", tmp_path, evidence,
                            stage="failure_learning", goal=GOAL,
                            outcome="the verification stage refused the candidate")
    result = asyncio.run(child.execute(request))
    assert result["stage"] == "failure_learning"
    assert result["lessons"] == [] and result["decisions"] == []
    assert result["reviewer_model"] == MODEL
    assert result["reviewer_digest"] == GroqModelSpec(MODEL).identity().sha256
    assert result["usage"]["role_calls"] == 2


def test_only_the_credential_reference_reaches_a_supervised_stage_child(
        tmp_path, coding_spec_data, credential):
    def worker_for(payload):
        config = tmp_path / f"operator-{len(payload['model'])}.json"
        config.write_text(json.dumps(payload), encoding="utf-8")
        config.chmod(0o600)
        return EvolveRuntimeWorker(client=StubClient(), project_id=PROJECT, config_path=config,
                                   work_root=tmp_path / "runs", max_rework=0, store=StubStore())

    hosted_environment = worker_for(groq_payload(coding_spec_data)).child_environment(tmp_path)
    assert hosted_environment[GROQ_KEY_FILE_ENV] == str(credential)
    # The reference only. Not the secret, and not this worker's own credential.
    assert KEY not in json.dumps(hosted_environment)
    assert not any(key.startswith("ORYVETA_WORKER") or "SUPABASE" in key
                   for key in hosted_environment)
    local_environment = worker_for(coding_spec_data).child_environment(tmp_path)
    assert GROQ_KEY_FILE_ENV not in local_environment


def test_a_hosted_worker_refuses_to_start_without_its_credential_reference(
        tmp_path, coding_spec_data, monkeypatch):
    monkeypatch.delenv(GROQ_KEY_FILE_ENV, raising=False)
    config = tmp_path / "operator.json"
    config.write_text(json.dumps(groq_payload(coding_spec_data)), encoding="utf-8")
    config.chmod(0o600)
    # A hosted configuration with no credential reference cannot complete a
    # single stage, so it is refused at startup rather than after claiming a
    # work item and spending an attempt on it.
    with pytest.raises(CodingError) as refused:
        EvolveRuntimeWorker(client=StubClient(), project_id=PROJECT, config_path=config,
                            work_root=tmp_path / "runs", max_rework=0, store=StubStore())
    assert refused.value.code == "model_credentials"
    assert os.environ.get(GROQ_KEY_FILE_ENV) is None
