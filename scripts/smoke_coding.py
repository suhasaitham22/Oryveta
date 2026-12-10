"""Exercise the real repair CLI on a deliberately defective two-file program.

Requires a provisioned inference provider and a preloaded local Docker image.
With ``--provider ollama`` (the default, unchanged for existing developers) the
model is a digest-pinned local Ollama model. With ``--provider groq`` it is an
operator-reviewed hosted model, and the credential comes only from the file
named by ``ORYVETA_GROQ_API_KEY_FILE``: this script never reads, prints or
passes a secret value, and the specification it writes carries none.

Checks always execute in local containers either way, and the repair cases,
goal, allowlists and expected results below are identical for both providers --
a provider is never given an easier contract to pass.

This is an integration smoke, not a coding-quality benchmark or a fake model.
A run with no usable credential is expected to fail with ``model_credentials``;
that is a real negative result about admission, not evidence of inference.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

GOAL = (
    "Fix numeric version ordering. The CLI reads a JSON list of dotted ASCII numeric version "
    "strings and returns the same strings sorted by the integer value of each component. "
    "For example, 1.2 sorts before 1.10, and 2.0 before 10.0. A proper prefix sorts first. "
    "Keep duplicates stable, preserve original spelling, and preserve the existing JSON "
    "error behavior for invalid input. Change only versions.py."
)
VERSIONS = '''import re


def sort_versions(values):
    if not isinstance(values, list) or any(
        not isinstance(value, str) or re.fullmatch(r"[0-9]+(?:\\.[0-9]+)*", value) is None
        for value in values
    ):
        raise ValueError("invalid versions")
    return sorted(values)
'''
ENTRY = '''import json
import sys
from versions import sort_versions

try:
    result = sort_versions(json.load(sys.stdin))
except (ValueError, TypeError):
    result = {"error": "invalid versions"}
print(json.dumps(result))
'''


def case(name, value, expected, kind):
    return {"name": name, "argv": ["python", "main.py"], "stdin": json.dumps(value),
            "expected_json": expected, "kind": kind}


PROVIDERS = ("ollama", "groq")
# The one environment reference a hosted run needs. Only the name appears here.
GROQ_KEY_FILE_ENV = "ORYVETA_GROQ_API_KEY_FILE"


def add_provider_arguments(parser: argparse.ArgumentParser) -> None:
    """The provider selection every repair-path smoke in this tree shares."""
    parser.add_argument("--provider", choices=PROVIDERS, default="ollama",
                        help="operator-pinned inference provider; defaults to local ollama")
    parser.add_argument("--model-digest", default=None,
                        help="SHA-256 of the installed local weights; ollama only")


def resolve_provider(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Refuse a digest a provider cannot honestly pin, or a missing local one.

    A hosted provider publishes no verifiable model weight digest, so accepting
    one would mean recording a fabricated identity. It is rejected rather than
    ignored.
    """
    if args.provider == "ollama":
        if not args.model_digest:
            parser.error("--model-digest is required for the ollama provider")
    elif args.model_digest is not None:
        parser.error("--model-digest is not accepted for the groq provider: a hosted provider "
                     "publishes no verifiable model weight digest")


def model_section(provider: str, model: str, digest: str | None, *,
                  context_tokens: int | None = None, output_tokens: int | None = None) -> dict:
    """The operator model section for one provider, carrying no secret at all.

    A hosted section always states its budgets because it has no local default
    worth inheriting; a local section states them only when a caller pins them,
    so an existing local configuration keeps exactly the shape it had.
    """
    if provider == "groq":
        return {"provider": "groq", "name": model,
                "context_tokens": 32768 if context_tokens is None else context_tokens,
                "output_tokens": 2048 if output_tokens is None else output_tokens}
    section = {"name": model, "digest": digest}
    if context_tokens is not None:
        section["context_tokens"] = context_tokens
    if output_tokens is not None:
        section["output_tokens"] = output_tokens
    return section


def specification(provider: str, model: str, digest: str | None, image: str,
                  context: str) -> dict:
    """The operator contract both the repair smoke and the re-verification smoke use."""
    return {
        "schema_version": 1,
        "model": model_section(provider, model, digest),
        "runner": {"image": image, "docker_context": context},
        "read_paths": ["main.py", "versions.py"], "write_paths": ["versions.py"],
        "development_checks": [
            case("numeric-order", ["1.10", "2.0", "1.2"], ["1.2", "1.10", "2.0"], "regression"),
            case("empty-list", [], [], "preserve"),
            case("invalid-input", ["1.x"], {"error": "invalid versions"}, "preserve"),
        ],
        "acceptance_checks": [
            case("major-order", ["10.0", "2.9", "2.10"], ["2.9", "2.10", "10.0"], "regression"),
            case("prefix-order", ["1.0.1", "1.0", "1", "0.9"], ["0.9", "1", "1.0", "1.0.1"], "preserve"),
            case("stable-duplicates", ["1.02", "1.2", "1.02", "1.10"], ["1.02", "1.2", "1.02", "1.10"], "regression"),
            case("original-spelling", ["01.2", "1.02", "1.10"], ["01.2", "1.02", "1.10"], "preserve"),
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True)
    add_provider_arguments(parser)
    parser.add_argument("--image", required=True, help="preloaded local sha256 image ID")
    parser.add_argument("--docker-context", default="default")
    parser.add_argument("--run-root", default=str(Path.home() / ".oryveta/repair-runs"))
    parser.add_argument("--output", required=True, help="new directory for retained evidence")
    args = parser.parse_args()
    resolve_provider(parser, args)
    contract = specification(args.provider, args.model, args.model_digest, args.image,
                             args.docker_context)
    with tempfile.TemporaryDirectory(prefix="oryveta-live-repair-") as directory:
        fixture = Path(directory)
        config = fixture / "operator.json"
        config.write_text(json.dumps(contract), encoding="utf-8")
        config.chmod(0o600)
        archive = fixture / "source.zip"
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("project/main.py", ENTRY)
            bundle.writestr("project/versions.py", VERSIONS)
        original = hashlib.sha256(archive.read_bytes()).hexdigest()
        command = [sys.executable, "-m", "oryveta_engine.coding_runtime", "--config", str(config),
                   "--source-zip", str(archive), "--goal", GOAL, "--run-root", args.run_root,
                   "--output", args.output]
        result = subprocess.run(command, env=os.environ.copy(), check=False)
        if result.returncode:
            # The CLI's own receipt is the honest record of why admission or
            # the repair failed, and a refused credential is a real negative
            # result rather than a crash. It is reported as the CLI classified
            # it, with no retry and no other provider attempted.
            refusal = Path(args.output) / "receipt.json"
            if refusal.is_file():
                receipt = json.loads(refusal.read_text())
                print(json.dumps({"smoke": "repair_cli_refused", "provider": args.provider,
                                  "status": receipt.get("status"),
                                  "error_code": receipt.get("error_code"),
                                  "model_calls": receipt.get("model_calls"),
                                  "candidate_exported":
                                      (Path(args.output) / "candidate.zip").exists()}))
            raise SystemExit(result.returncode)
        receipt = json.loads((Path(args.output) / "receipt.json").read_text())
        if receipt["status"] != "needs_review" or receipt["verification"] != "passed":
            raise RuntimeError("the real repair did not pass its independent contracts")
        if hashlib.sha256(archive.read_bytes()).hexdigest() != original:
            raise RuntimeError("the input archive was modified")
        candidate = Path(args.output) / "candidate.zip"
        if hashlib.sha256(candidate.read_bytes()).hexdigest() != receipt["candidate_archive_sha256"]:
            raise RuntimeError("the exported candidate does not match its recorded digest")
        print(json.dumps({"smoke": "real_model_and_containers", "provider": args.provider,
                          "model_identity": receipt["model_identity"],
                          "checks_passed": receipt["checks_passed"],
                          "model_turns": receipt["turns"], "tool_calls": receipt["tool_calls"],
                          "tokens_observed": receipt["tokens_observed"],
                          "publication": receipt["publication"]}))


if __name__ == "__main__":
    main()
