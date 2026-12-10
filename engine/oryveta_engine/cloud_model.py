"""Operator-pinned Groq inference, and the one factory that selects a provider.

This adapter is the remote half of the same boundary ``coding_model`` provides
locally. The model remains a bounded suggestion source and never an authority:
it does not choose the origin, the served model, the runner image, a command or
an expected value. Requests go to exactly one compiled-in HTTPS origin with no
redirects, no ambient proxy, no ambient credential and no configurable endpoint.

Honest identity. A hosted provider publishes no verifiable weight digest, so
nothing here reports one. What is pinned, and what the provenance SHA covers, is
a *binding*: the provider, its fixed origin and the reviewed model id. The
observed identity and private receipt tag the SHA's meaning explicitly; the
configuration carries a provider tag and accepts no hosted weight digest.
Reaching this provider is not evidence of a deployed cloud sandbox: containers,
checks and approval authority are unchanged and remain with the controller.

Credentials. The only accepted source is a file named by
``ORYVETA_GROQ_API_KEY_FILE``: bounded, regular, owner-private and not a
symlink. The secret and its path never enter a configuration, a receipt, a model
identity, a configuration fingerprint, a prompt, a container or an error
message. A missing or unsafe credential fails as ``model_credentials`` *before*
any inference, and never falls back to a local model.

Failure codes (``CodingError``; messages never carry upstream bodies or secrets):

* ``invalid_config``     operator model spec, origin or budgets are not approved.
* ``model_credentials``  the credential file or the provider's acceptance of it
  failed; distinct from a malformed configuration and from an absent model.
* ``invalid_request``    the controller passed messages, tools, a schema or
  limits this boundary cannot send, including an unanswerable tool history.
* ``model_unavailable``  unreachable origin, failing status, or a model this
  account is not served.
* ``model_quota``        the provider refused further capacity for this account.
* ``model_changed``      a different model answered the request.
* ``provider_contract``  malformed, oversized, truncated, refused or
  unaccountable reply.
* ``model_timeout``      the bounded deadline expired.

None of these is retried here. A 401, 402, 429 or 5xx is a durable answer about
this run, and a second identical request would only spend the same allowance
again. The typed roles retain bounded rework for a reply that fails *their own*
Pydantic contract, and every such attempt is charged to the shared ledger.
"""
from __future__ import annotations

import asyncio
import math
import os
import re
import stat
from typing import Any
from urllib.parse import urlsplit

import httpx

from .coding_contract import (
    GROQ_MODELS, GROQ_ORIGIN, GROQ_PROVIDER, PROVIDER_LABELS, CodingError, GroqModelSpec,
    ModelReply, ModelSpec, ToolCall, canonical_json, strict_json,
)
from .coding_model import (
    FRAMING_TOKENS, MAX_CONTENT_BYTES, MAX_TOOL_ARGUMENT_BYTES, MAX_TOOL_CALLS, MAX_TURN_SECONDS,
    LocalToolModel, prompt_bound, validate_native_messages, validate_offered_tools,
)
from .model_runtime import MAX_PROVIDER_RESPONSE_BYTES

# The only way a credential reaches this process. A path, never a secret value,
# and never written into a configuration file the project can read.
GROQ_KEY_FILE_ENV = "ORYVETA_GROQ_API_KEY_FILE"
MAX_KEY_FILE_BYTES = 1024
MAX_REFERENCE_LENGTH = 4096
# A provider API key is one bounded opaque token. A file holding anything else
# is refused rather than sent to an origin.
API_KEY_PATTERN = re.compile(r"[A-Za-z0-9_-]{20,256}")

TOOL_CALL_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,128}")
MAX_CATALOGUE_ENTRIES = 512
VERIFY_TIMEOUT_SECONDS = 20.0
# The response-format name is this boundary's own label, not an operator value.
SCHEMA_NAME = "oryveta_role_output"
MAX_SCHEMA_NODES = 1024
MAX_SCHEMA_DEPTH = 24
# gpt-oss always reasons; the graded levels it accepts are low, medium and high
# (never `none`). The lowest level keeps an answer inside the operator's output
# allowance, which also bounds the reasoning charged to it.
REASONING_EFFORT = "low"
# The standing tier, stated explicitly so no automatic escalation to another
# tier can be selected on this account's behalf.
SERVICE_TIER = "on_demand"

# Every field a reply message may name. An unknown field means the provider
# contract moved, which is refused rather than ignored.
MESSAGE_FIELDS = frozenset({
    "role", "content", "tool_calls", "reasoning", "reasoning_content", "refusal", "annotations",
    "executed_tools", "function_call", "audio",
})
# Fields that were disabled or are not an answer. Present and non-empty is a
# refusal, never something to strip and continue from.
DISABLED_MESSAGE_FIELDS = ("reasoning", "reasoning_content", "refusal", "annotations",
                           "executed_tools", "function_call", "audio")
FINISH_REASONS = frozenset({"stop", "tool_calls"})
# Keywords constrained decoding does not accept. A schema carrying one would be
# answered loosely or rejected upstream, so it is refused here instead.
UNSUPPORTED_SCHEMA_KEYS = frozenset({
    "oneOf", "not", "patternProperties", "dependentSchemas", "dependentRequired", "if", "then",
    "else", "unevaluatedProperties", "unevaluatedItems",
})


# -- credentials ----------------------------------------------------------


def credential_reference() -> str:
    """The approved credential-file reference, without reading the secret.

    A supervising process needs to hand this reference to a trusted child
    without ever holding the key itself, so the path is validated for shape
    only. The value is deliberately not included in the failure message.
    """
    value = os.environ.get(GROQ_KEY_FILE_ENV) or ""
    if (not value or not os.path.isabs(value) or len(value) > MAX_REFERENCE_LENGTH
            or any(ord(character) < 32 for character in value)):
        raise CodingError(
            "model_credentials",
            f"a Groq run requires {GROQ_KEY_FILE_ENV} to name an absolute path to an "
            "operator-private credential file")
    return value


def read_api_key(reference: str | None = None) -> str:
    """Read one bounded API key from an owner-private regular file.

    The file must be a real file this operator owns, unreadable by anyone else,
    reached without following a symlink, and small enough to be a key. Nothing
    here returns, logs or raises the path or the secret: a caller gets the key
    or a sanitized ``model_credentials`` refusal.
    """
    path = credential_reference() if reference is None else reference
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("not a regular file")
            if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
                raise ValueError("not owner private")
            payload = handle.read(MAX_KEY_FILE_BYTES + 1)
        if len(payload) > MAX_KEY_FILE_BYTES:
            raise ValueError("larger than a key")
        key = payload.decode("ascii").strip()
    except (OSError, ValueError, UnicodeError):
        raise CodingError(
            "model_credentials",
            "the Groq credential file must be a bounded, owner-private, regular file this "
            "operator owns") from None
    return checked_api_key(key)


def checked_api_key(key: object) -> str:
    """One bounded opaque token, or a refusal that does not echo the value."""
    if not isinstance(key, str) or not API_KEY_PATTERN.fullmatch(key):
        raise CodingError("model_credentials",
                          "the Groq credential is not one bounded opaque API key")
    return key


# -- the wire -------------------------------------------------------------


def fixed_origin() -> str:
    """Re-prove the compiled origin: one HTTPS host, one path, no credentials."""
    url = urlsplit(GROQ_ORIGIN)
    if (url.scheme != "https" or url.hostname != "api.groq.com" or url.port is not None
            or url.username or url.password or url.path != "/openai/v1"
            or url.query or url.fragment):
        raise CodingError("invalid_config", "the Groq origin is not the approved HTTPS endpoint")
    return GROQ_ORIGIN


def validate_strict_schema(schema: object) -> dict[str, Any]:
    """Require the closed, fully required object schema strict mode needs.

    Constrained decoding guarantees the answer matches the schema only when
    every object is closed and every property is required. The role's own
    Pydantic contract still validates the value afterwards; this refuses a
    weakened wire schema rather than quietly asking for a looser answer. The
    transformation itself is not invented here: the role adapter runs Pydantic
    AI's own strict-mode schema transformer and this is the check that it did.
    """
    if not isinstance(schema, dict) or schema.get("type") != "object":
        raise CodingError("invalid_request", "structured output requires an object schema")
    pending: list[tuple[object, int]] = [(schema, 0)]
    nodes = 0
    while pending:
        node, depth = pending.pop()
        if isinstance(node, list):
            pending.extend((item, depth) for item in node)
            continue
        if not isinstance(node, dict):
            continue
        nodes += 1
        if nodes > MAX_SCHEMA_NODES or depth > MAX_SCHEMA_DEPTH:
            raise CodingError("invalid_request",
                              "the output schema is larger or deeper than this boundary sends")
        if UNSUPPORTED_SCHEMA_KEYS.intersection(node):
            raise CodingError("invalid_request",
                              "the output schema uses keywords constrained decoding rejects")
        properties = node.get("properties")
        if properties is not None or node.get("type") == "object":
            if node.get("additionalProperties") is not False:
                raise CodingError("invalid_request",
                                  "every object in a strict output schema must be closed")
            if not isinstance(properties, dict) or any(not isinstance(key, str)
                                                       for key in properties):
                raise CodingError("invalid_request",
                                  "a strict output schema object declares no usable properties")
            required = node.get("required", [])
            if (not isinstance(required, list) or any(not isinstance(key, str) for key in required)
                    or sorted(required) != sorted(properties)):
                raise CodingError(
                    "invalid_request",
                    "every property of a strict output schema object must be required")
        for key, value in node.items():
            # These dictionaries map arbitrary names to schemas. Their keys
            # are property/definition names, not JSON Schema keywords.
            if key in {"properties", "$defs", "definitions"} and isinstance(value, dict):
                pending.extend((child, depth + 1) for child in value.values())
            elif key in {"items", "additionalItems", "additionalProperties", "propertyNames",
                         "contains", "anyOf", "allOf", "prefixItems"}:
                pending.append((value, depth + 1))
    return schema


def openai_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Translate the validated native conversation into OpenAI chat messages.

    The controller's internal format names the tool a result answers; this wire
    format refers to a call identifier instead, so the association has to be
    reconstructed. It is reconstructed from the order the loop actually
    produced: it appends one tool message per call, in call order, so a result
    answers the oldest outstanding call and a repeated tool name still resolves
    to the right one. A history whose results cannot be matched one to one --
    an unanswered call, an extra result, a result naming a different tool -- is
    refused rather than sent with a guessed association. No tool request is
    ever read out of prose.
    """
    translated: list[dict[str, Any]] = []
    pending: list[tuple[str, str]] = []
    issued = 0
    for message in messages:
        role = message["role"]
        if role in {"system", "user"}:
            if pending:
                raise CodingError("invalid_request",
                                  "a tool call was left unanswered before a prompt message")
            translated.append({"role": role, "content": message["content"]})
        elif role == "assistant":
            if pending:
                raise CodingError("invalid_request",
                                  "a tool call was left unanswered before the next reply")
            entry: dict[str, Any] = {"role": "assistant"}
            content = message.get("content", "")
            calls = message.get("tool_calls") or []
            if content or not calls:
                entry["content"] = content
            for call in calls:
                function = call["function"]
                identifier = f"call_{issued:04d}"
                issued += 1
                entry.setdefault("tool_calls", []).append({
                    "id": identifier, "type": "function",
                    "function": {"name": function["name"],
                                 "arguments": canonical_json(function["arguments"])}})
                pending.append((identifier, function["name"]))
            translated.append(entry)
        else:
            if not pending:
                raise CodingError("invalid_request",
                                  "a tool result answers no outstanding tool call")
            identifier, name = pending.pop(0)
            if name != message["tool_name"]:
                raise CodingError("invalid_request",
                                  "a tool result does not answer the tool call it follows")
            # Deliberately no `name` field: this provider refuses a named
            # message, and the identifier is what carries the association.
            translated.append({"role": "tool", "tool_call_id": identifier,
                               "content": message["content"]})
    if pending:
        raise CodingError("invalid_request", "a tool call in this history was never answered")
    return translated


def model_prompt_bound(spec: ModelSpec | GroqModelSpec, messages: list[dict[str, Any]],
                       tools: list[dict[str, Any]], *,
                       output_schema: dict[str, Any] | None = None) -> int:
    """Reserve the same wire-format bound the selected adapter will enforce."""
    if isinstance(spec, GroqModelSpec):
        messages = openai_messages(messages)
    elif not isinstance(spec, ModelSpec):
        raise CodingError("invalid_config", "a validated operator model spec is required")
    return prompt_bound(messages, tools, output_schema=output_schema)


def _status_error(status: int) -> CodingError:
    """Map a refusal onto a durable code; none of these is ever retried."""
    if status in {401, 403}:
        return CodingError("model_credentials",
                           "Groq rejected the configured credential for this request")
    if status in {402, 429}:
        return CodingError("model_quota",
                           "Groq refused further capacity for this account; it is not retried")
    if status == 400:
        return CodingError("provider_contract", "Groq refused the request this boundary sent")
    if status == 404:
        return CodingError("model_unavailable", "the configured Groq model is not available")
    return CodingError("model_unavailable", f"the Groq endpoint returned HTTP {status}")


def _usage(usage: object, bound: int, max_output_tokens: int) -> tuple[int, int]:
    """Require complete, in-bound accounting, reasoning tokens included.

    These models reason internally even when none of it is returned, and that
    reasoning is charged to ``completion_tokens``. Bounding that number by the
    operator's own output allowance is therefore what keeps a hidden chain of
    thought from spending anything unaccounted for.
    """
    if not isinstance(usage, dict):
        raise CodingError("provider_contract", "Groq reported no token usage")
    used_input = usage.get("prompt_tokens")
    used_output = usage.get("completion_tokens")
    if (type(used_input) is not int or type(used_output) is not int
            or not 0 <= used_input <= bound or not 0 <= used_output <= max_output_tokens):
        raise CodingError("provider_contract", "Groq reported untrustworthy token usage")
    total = usage.get("total_tokens")
    if total is not None and (type(total) is not int or total != used_input + used_output):
        raise CodingError("provider_contract", "the reported token total is not accountable")
    details = usage.get("completion_tokens_details")
    if details is not None:
        if not isinstance(details, dict):
            raise CodingError("provider_contract", "the reported usage breakdown is unusable")
        reasoning = details.get("reasoning_tokens")
        if reasoning is not None and (type(reasoning) is not int
                                      or not 0 <= reasoning <= used_output):
            raise CodingError("provider_contract",
                              "the reported reasoning tokens are not accounted for")
    return used_input, used_output


def _reply_calls(value: object, tool_names: frozenset[str]) -> tuple[ToolCall, ...]:
    """Accept only function calls for tools that were actually offered."""
    if value is None:
        return ()
    if not isinstance(value, list) or len(value) > MAX_TOOL_CALLS:
        raise CodingError("provider_contract",
                          "Groq requested an unsupported number of tool calls")
    calls = []
    for item in value:
        if (not isinstance(item, dict) or set(item) - {"id", "index", "type", "function"}
                or item.get("type", "function") != "function"):
            raise CodingError("provider_contract", "a tool call has an unexpected shape")
        identifier = item.get("id")
        if identifier is not None and (not isinstance(identifier, str)
                                       or not TOOL_CALL_ID_PATTERN.fullmatch(identifier)):
            raise CodingError("provider_contract", "a tool call identifier is invalid")
        index = item.get("index", 0)
        if type(index) is not int or not 0 <= index < MAX_TOOL_CALLS:
            raise CodingError("provider_contract", "a tool call index is out of range")
        function = item.get("function")
        if not isinstance(function, dict) or set(function) - {"name", "arguments"}:
            raise CodingError("provider_contract", "a tool call has an unexpected shape")
        name = function.get("name")
        if not isinstance(name, str) or name not in tool_names:
            raise CodingError("provider_contract", "Groq requested a tool that was not offered")
        arguments = function.get("arguments")
        if (not isinstance(arguments, str)
                or len(arguments.encode("utf-8")) > MAX_TOOL_ARGUMENT_BYTES):
            raise CodingError("provider_contract",
                              "tool call arguments are not a bounded JSON string")
        try:
            parsed = strict_json(arguments)
        except (ValueError, UnicodeError, RecursionError):
            raise CodingError("provider_contract",
                              "tool call arguments are not unambiguous JSON") from None
        if not isinstance(parsed, dict) or any(not isinstance(key, str) for key in parsed):
            raise CodingError("provider_contract",
                              "tool call arguments must be a JSON object")
        calls.append(ToolCall(name, parsed))
    return tuple(calls)


class GroqToolModel:
    """One operator-pinned Groq model, reachable only through its fixed origin.

    ``transport`` is an in-process test seam. It replaces the socket layer only;
    the origin policy, the model allowlist, the request shape and the reply
    contract still apply. ``api_key`` is the same kind of seam for the
    credential file, so a test never needs a real secret and the real path still
    refuses an unsafe file.
    """

    provider = GROQ_PROVIDER
    provider_label = PROVIDER_LABELS[GROQ_PROVIDER]

    def __init__(self, spec: GroqModelSpec, *, transport: httpx.AsyncBaseTransport | None = None,
                 api_key: str | None = None):
        if not isinstance(spec, GroqModelSpec):
            raise CodingError("invalid_config",
                              "a validated operator Groq model spec is required")
        if spec.provider != GROQ_PROVIDER or spec.name not in GROQ_MODELS:
            raise CodingError("invalid_config",
                              "the Groq model is not in the reviewed operator allowlist")
        if (type(spec.context_tokens) is not int or type(spec.output_tokens) is not int
                or not 1024 <= spec.context_tokens <= 1_048_576
                or not 1 <= spec.output_tokens < spec.context_tokens - FRAMING_TOKENS):
            raise CodingError("invalid_config", "the model context and output budgets conflict")
        self.spec = spec
        # A provider binding, named as such. It is never reported as a weight
        # digest and no operator can supply it.
        self.identity = spec.identity()
        self._origin = fixed_origin()
        # Credentials are resolved here, before any inference is attempted, so
        # a missing or unsafe key fails the run instead of a turn.
        self._key = read_api_key() if api_key is None else checked_api_key(api_key)
        self._transport = transport

    async def verify(self) -> dict[str, Any]:
        """Confirm the pinned model is actually served to this account.

        This is a readiness and selection check, not a weight attestation: the
        provider exposes no weight digest to re-check, so the recorded identity
        stays the binding it is. The catalogue is read with the configured
        credential, which also proves the credential is accepted before a turn
        spends anything.
        """
        async def probe() -> dict[str, Any]:
            async with self._client(VERIFY_TIMEOUT_SECONDS) as client:
                body = await self._request(client, "GET", "/models")
            entry = self._catalogue_entry(body)
            observed = {"provider": GROQ_PROVIDER, "identity_kind": self.identity.kind,
                        "name": self.spec.name, "identity_sha256": self.identity.sha256,
                        "origin": self._origin}
            window = entry.get("context_window")
            if isinstance(window, int):
                observed["context_window"] = window
            return observed

        try:
            return await asyncio.wait_for(probe(), timeout=VERIFY_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            raise CodingError("model_timeout",
                              "Groq model verification exceeded its deadline") from None

    async def turn(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], *,
                   max_output_tokens: int, timeout_seconds: float,
                   output_schema: dict[str, Any] | None = None) -> ModelReply:
        """Run one bounded turn: either native tools, or one schema-constrained
        answer. Never both, because this provider refuses tools and a response
        format in the same request, and a read-only role has no tools anyway.
        """
        messages = validate_native_messages(messages)
        tool_names = validate_offered_tools(tools)
        if output_schema is not None:
            if tools:
                raise CodingError("invalid_request",
                                  "structured output and native tools cannot share one request")
            validate_strict_schema(output_schema)
        if (type(max_output_tokens) is not int
                or not 1 <= max_output_tokens <= self.spec.output_tokens):
            raise CodingError("invalid_request",
                              "the output token limit is outside the configured budget")
        if (type(timeout_seconds) not in {int, float} or not math.isfinite(timeout_seconds)
                or not 1 <= timeout_seconds <= MAX_TURN_SECONDS):
            raise CodingError("invalid_request", "a turn deadline must be 1 to 600 seconds")
        # The admission bound is measured on the messages that are actually
        # sent, not on the internal form, so the usage this provider reports is
        # checked against the real request rather than against a smaller
        # estimate of it.
        wire = openai_messages(messages)
        bound = prompt_bound(wire, tools, output_schema=output_schema)
        if bound + max_output_tokens > self.spec.context_tokens:
            raise CodingError("invalid_request",
                              "the prompt reservation and output limit exceed the model context")
        try:
            return await asyncio.wait_for(
                self._turn(wire, tools, tool_names, bound, max_output_tokens,
                           float(timeout_seconds), output_schema),
                timeout=timeout_seconds)
        except asyncio.TimeoutError:
            raise CodingError("model_timeout", "the Groq turn exceeded its deadline") from None

    async def _turn(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                    tool_names: frozenset[str], bound: int, max_output_tokens: int,
                    timeout_seconds: float,
                    output_schema: dict[str, Any] | None) -> ModelReply:
        payload: dict[str, Any] = {
            "model": self.spec.name,
            "messages": messages,
            "stream": False,
            "n": 1,
            "temperature": 0,
            "top_p": 1,
            "max_completion_tokens": max_output_tokens,
            # These models do not accept `reasoning_format`; `include_reasoning`
            # is how they are told to return none of it, and the two parameters
            # are mutually exclusive. The reasoning still happens and is still
            # charged to `completion_tokens`, which `_usage` bounds.
            "include_reasoning": False,
            "reasoning_effort": REASONING_EFFORT,
            "service_tier": SERVICE_TIER,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
            # These models do not support parallel tool use, and the loop
            # settles one tool result per call in order.
            payload["parallel_tool_calls"] = False
        if output_schema is not None:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": SCHEMA_NAME, "strict": True, "schema": output_schema},
            }
        async with self._client(timeout_seconds) as client:
            body = await self._request(client, "POST", "/chat/completions", payload)
        try:
            return self._reply(body, tool_names, bound, max_output_tokens)
        except (ValueError, TypeError, UnicodeError, RecursionError):
            raise CodingError("provider_contract", "Groq returned invalid content") from None

    def _client(self, timeout: float) -> httpx.AsyncClient:
        """One client for one origin.

        ``trust_env=False`` keeps an ambient proxy, certificate bundle or
        credential out of the request, and redirects are refused so no response
        can move the pinned origin.
        """
        return httpx.AsyncClient(
            base_url=self._origin, timeout=timeout, trust_env=False, follow_redirects=False,
            transport=self._transport,
            headers={"authorization": f"Bearer {self._key}",
                     "content-type": "application/json", "accept": "application/json"})

    async def _request(self, client: httpx.AsyncClient, method: str, path: str,
                       payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """Bounded request and response; the cap applies before data is buffered.

        No upstream body, header or status text reaches a message, a record or
        an operator's terminal: only this boundary's own code and a status
        number do.
        """
        data = bytearray()
        try:
            async with client.stream(method, path, json=payload) as response:
                if response.status_code != 200:
                    raise _status_error(response.status_code)
                async for chunk in response.aiter_bytes():
                    if len(data) + len(chunk) > MAX_PROVIDER_RESPONSE_BYTES:
                        raise CodingError("provider_contract",
                                          "the Groq response exceeds its size limit")
                    data.extend(chunk)
        except httpx.TimeoutException:
            raise CodingError("model_timeout", "Groq did not answer in time") from None
        except httpx.HTTPError:
            raise CodingError("model_unavailable", "the Groq endpoint is unreachable") from None
        try:
            body = strict_json(bytes(data))
        except (ValueError, UnicodeError, RecursionError):
            raise CodingError("provider_contract", "Groq returned unusable JSON") from None
        if not isinstance(body, dict):
            raise CodingError("provider_contract", "Groq returned an unexpected JSON shape")
        return body

    def _catalogue_entry(self, body: dict[str, Any]) -> dict[str, Any]:
        """Locate the exact configured model in the account's own catalogue."""
        models = body.get("data")
        if not isinstance(models, list) or len(models) > MAX_CATALOGUE_ENTRIES:
            raise CodingError("provider_contract", "the Groq model catalogue is unusable")
        for entry in models:
            if not isinstance(entry, dict):
                raise CodingError("provider_contract", "the Groq model catalogue is unusable")
            if entry.get("id") != self.spec.name:
                continue
            if entry.get("active") is False:
                raise CodingError("model_unavailable",
                                  "the configured Groq model is not currently served")
            window = entry.get("context_window")
            if window is not None and (type(window) is not int
                                       or window < self.spec.context_tokens):
                raise CodingError("invalid_config",
                                  "the configured context budget exceeds the served window")
            return entry
        raise CodingError("model_unavailable",
                          "the configured model is not offered to this Groq account")

    def _reply(self, body: dict[str, Any], tool_names: frozenset[str], bound: int,
               max_output_tokens: int) -> ModelReply:
        if body.get("object") not in {None, "chat.completion"}:
            raise CodingError("provider_contract", "Groq returned an unexpected object type")
        if body.get("model") != self.spec.name:
            raise CodingError("model_changed", "a different model answered the request")
        choices = body.get("choices")
        if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
            raise CodingError("provider_contract", "the Groq reply did not carry one choice")
        choice = choices[0]
        reason = choice.get("finish_reason")
        if reason == "length":
            raise CodingError("provider_contract", "the Groq reply was truncated")
        if reason in {"content_filter", "refusal"}:
            raise CodingError("provider_contract", "the model refused to answer the request")
        if reason not in FINISH_REASONS:
            raise CodingError("provider_contract", "the Groq reply did not finish cleanly")
        message = choice.get("message")
        if not isinstance(message, dict) or set(message) - MESSAGE_FIELDS:
            raise CodingError("provider_contract",
                              "the Groq reply has an unexpected message shape")
        if message.get("role") != "assistant":
            raise CodingError("provider_contract", "the Groq reply used an unexpected role")
        if any(message.get(field) for field in DISABLED_MESSAGE_FIELDS):
            # Reasoning was disabled and a refusal is not an answer. Content
            # this boundary asked not to receive is refused, never stripped, so
            # no hidden text can reach a reply or an operator record.
            raise CodingError("provider_contract",
                              "the Groq reply carried content that was disabled")
        content = message.get("content")
        content = "" if content is None else content
        if not isinstance(content, str) or len(content.encode("utf-8")) > MAX_CONTENT_BYTES:
            raise CodingError("provider_contract", "the Groq reply text is invalid or too large")
        calls = _reply_calls(message.get("tool_calls"), tool_names)
        if reason == "tool_calls" and not calls:
            raise CodingError("provider_contract", "the Groq reply named no tool call to run")
        if not content.strip() and not calls:
            raise CodingError("provider_contract", "the Groq reply has no usable output")
        used_input, used_output = _usage(body.get("usage"), bound, max_output_tokens)
        return ModelReply(content, calls, used_input, used_output)


def build_model(spec: ModelSpec | GroqModelSpec, *,
                transport: httpx.AsyncBaseTransport | None = None
                ) -> LocalToolModel | GroqToolModel:
    """Construct the one adapter the operator's provider tag selects.

    This is the only place a provider tag chooses an adapter, and there is no
    fallback in either direction: a Groq configuration never reaches Ollama
    when its credential or the provider is unavailable, and a local
    configuration never reaches the network. A run therefore either uses the
    provider the operator pinned or fails with a durable code.
    """
    if isinstance(spec, GroqModelSpec):
        return GroqToolModel(spec, transport=transport)
    if isinstance(spec, ModelSpec):
        return LocalToolModel(spec, transport=transport)
    raise CodingError("invalid_config", "a validated operator model spec is required")


def required_credential_reference(*specs: ModelSpec | GroqModelSpec) -> str | None:
    """The credential reference a trusted child needs, or ``None``.

    A supervising worker propagates exactly this one reference and nothing
    else: never the secret, never a control-plane session and never a lease
    token. When no pinned spec is a hosted one, nothing is propagated at all.
    """
    if not any(isinstance(spec, GroqModelSpec) for spec in specs):
        return None
    return credential_reference()
