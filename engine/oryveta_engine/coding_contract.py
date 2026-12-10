"""Shared contracts for the fixed-policy repair loop and its pinned models.

This surface does not grant access: the operator configuration, isolated runner
and controller-owned verifier enforce the boundaries independently of the model.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from hashlib import sha256
from typing import Any


class CodingError(RuntimeError):
    """A safe operational failure code; messages must not contain upstream bodies."""

    def __init__(self, code: str, message: str, *, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.details = details or {}


def strict_json(value: str | bytes) -> Any:
    """Reject ambiguous duplicate keys and non-JSON numeric constants."""
    def pairs(items):
        result = {}
        for key, item in items:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = item
        return result

    def constant(_value):
        raise ValueError("non-finite JSON number")

    return json.loads(value, object_pairs_hook=pairs, parse_constant=constant)


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False)


# The two inference providers this boundary supports, and nothing else. The tag
# is the operator's, never a model's, and it selects which adapter may run at
# all: there is no gateway, no fallback and no provider guessing anywhere.
LOCAL_PROVIDER = "ollama"
GROQ_PROVIDER = "groq"
# The adapter identity each provider reports to the typed role framework. It is
# not a hosted vendor's own product name: it states which of this project's
# boundaries answered, and whether that boundary was local or remote.
PROVIDER_LABELS = {LOCAL_PROVIDER: "oryveta-local-ollama", GROQ_PROVIDER: "oryveta-groq-cloud"}

# The single fixed Groq origin. It is compiled in rather than configured, so no
# operator value, environment variable or response redirect can move it.
GROQ_ORIGIN = "https://api.groq.com/openai/v1"
# The reviewed hosted models, by exact id. Both support the strict structured
# output and the native tool calling this workflow needs.
GROQ_MODELS = ("openai/gpt-oss-20b", "openai/gpt-oss-120b")
GROQ_BINDING_SCHEMA = 1

# What a pinned model's SHA is actually evidence of. These two never mean the
# same thing and are never reported interchangeably.
WEIGHTS_IDENTITY = "local_weights_sha256"
BINDING_IDENTITY = "provider_binding_sha256"


@dataclass(frozen=True)
class ModelIdentity:
    """One pinned model identity, with the meaning of its SHA stated explicitly.

    Several records in this project are bound to a 64 character SHA, and the
    two model kinds can supply one, but they are not the same claim:

    * ``local_weights_sha256`` is the digest of model weights installed on this
      host, re-checked against the serving catalogue before and after a call.
      It is evidence about the bytes that produced an answer.
    * ``provider_binding_sha256`` is the digest of a canonical descriptor of
      the remote binding a run is pinned to -- the provider, its fixed origin
      and the model id. A hosted provider publishes no verifiable weight
      digest, so this is evidence about *what was selected*, never about what
      weights ran and never a claim that weights were downloaded.

    The observed identity and receipts state the kind beside the SHA. Operator
    configuration distinguishes providers explicitly and accepts a weight
    digest only for the local model kind.
    """

    provider: str
    kind: str
    sha256: str
    name: str


@dataclass(frozen=True)
class ModelSpec:
    """An operator-pinned local Ollama model, identified by its real weights."""

    name: str
    digest: str
    endpoint: str = "http://127.0.0.1:11434"
    context_tokens: int = 16384
    output_tokens: int = 1024
    provider: str = LOCAL_PROVIDER

    def identity(self) -> ModelIdentity:
        digest = self.digest.removeprefix("sha256:").lower() \
            if isinstance(self.digest, str) else ""
        return ModelIdentity(self.provider, WEIGHTS_IDENTITY, digest, self.name)


@dataclass(frozen=True)
class GroqModelSpec:
    """An operator-pinned reviewed Groq model, identified by its remote binding.

    Deliberately not a ``ModelSpec``: it has no ``digest`` attribute at all, so
    no caller can read a remote binding as if it were a weight digest, and no
    operator can supply a fabricated one. It also carries no endpoint override
    and no credential: the origin is compiled in, and the secret lives only in
    an operator-owned file named by the environment, never in a configuration,
    a receipt or a configuration fingerprint.
    """

    name: str
    context_tokens: int = 32768
    output_tokens: int = 2048
    provider: str = GROQ_PROVIDER

    def binding(self) -> dict[str, Any]:
        """The exact descriptor this spec's provenance SHA is taken over."""
        return {"binding_schema": GROQ_BINDING_SCHEMA, "provider": self.provider,
                "origin": GROQ_ORIGIN, "model": self.name}

    def identity(self) -> ModelIdentity:
        descriptor = canonical_json(self.binding()).encode("utf-8")
        return ModelIdentity(self.provider, BINDING_IDENTITY,
                             sha256(descriptor).hexdigest(), self.name)


@dataclass(frozen=True)
class RunnerSpec:
    image: str
    docker_context: str = "default"
    timeout_seconds: int = 15
    memory_mb: int = 256
    cpus: float = 1.0
    pids: int = 64
    tmpfs_mb: int = 64
    output_bytes: int = 16384


@dataclass(frozen=True)
class LoopLimits:
    turns: int = 20
    tool_calls: int = 60
    total_tokens: int = 64000
    wall_seconds: int = 600


@dataclass(frozen=True)
class CheckSpec:
    name: str
    argv: tuple[str, ...]
    stdin: str
    expected_json: Any
    kind: str = "regression"
    expected_exit_code: int = 0


@dataclass(frozen=True)
class FactorySpec:
    model: ModelSpec | GroqModelSpec
    runner: RunnerSpec
    limits: LoopLimits
    read_paths: tuple[str, ...]
    write_paths: tuple[str, ...]
    development_checks: tuple[CheckSpec, ...]
    acceptance_checks: tuple[CheckSpec, ...]
    digest: str


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ModelReply:
    content: str
    calls: tuple[ToolCall, ...]
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class ProcessResult:
    exit_code: int
    stdout: bytes
    stderr: bytes
    duration_seconds: float
    container_name: str
