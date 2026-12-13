"""Open Factory Spec (v0.1) loader, validator, and Oryveta adapter.

Implements the portable, repository-native directory layout defined by the Open
Factory Spec (`factory.yaml`, `workers/<name>/worker.md`, `stages/<name>.md`,
`runners/<name>.yaml`, `skills/**/SKILL.md`, `scorers/<slug>/scorer.md`), while
preserving Oryveta's strict security boundary: untrusted repository files may
declare workflows, prompts, and desired checks, but never widen sandbox network
access, host privileges, or credential authority.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from .coding_contract import GROQ_MODELS, GROQ_PROVIDER, LOCAL_PROVIDER, CodingError

OPEN_FACTORY_SCHEMA_VERSION = "0.1"
MAX_SPEC_FILE_BYTES = 128 * 1024
MAX_TREE_FILES = 256
RESERVED_STAGE_NAMES = frozenset({"start", "end", "foreman"})
IDENTIFIER_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}$")
STAGE_NAME_RE = re.compile(r"^[^/\s][^/]{0,79}$")


class FactorySpecError(CodingError):
    """Raised when an Open Factory Spec directory violates schema or policy."""

    def __init__(self, code: str, message: str, *, details: dict[str, Any] | None = None):
        super().__init__(code, message, details=details)


class _StrictSafeLoader(yaml.SafeLoader):
    """YAML SafeLoader that rejects duplicate mapping keys per SPEC.md §3."""


def _construct_mapping_no_duplicates(loader: _StrictSafeLoader, node: yaml.MappingNode,
                                     deep: bool = False) -> dict[Any, Any]:
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise FactorySpecError("duplicate_yaml_key",
                                   f"duplicate mapping key in YAML: {key!r}")
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_StrictSafeLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_mapping_no_duplicates,
)


def parse_yaml_mapping(raw: str, *, context: str = "YAML file") -> dict[str, Any]:
    """Parse UTF-8 YAML strictly as a mapping, rejecting duplicate keys."""
    if len(raw.encode("utf-8")) > MAX_SPEC_FILE_BYTES:
        raise FactorySpecError("spec_file_too_large", f"{context} exceeds size limit")
    try:
        parsed = yaml.load(raw, Loader=_StrictSafeLoader)  # nosec B506
    except FactorySpecError:
        raise
    except yaml.YAMLError as exception:
        raise FactorySpecError("invalid_yaml", f"{context} is not valid YAML") from exception
    if not isinstance(parsed, dict):
        raise FactorySpecError("invalid_yaml_mapping", f"{context} must be a YAML mapping")
    return parsed


def parse_frontmatter(raw: str, *, context: str = "Markdown file") -> tuple[dict[str, Any], str]:
    """Split YAML frontmatter fenced by `---` and raw Markdown body per SPEC.md §3."""
    if len(raw.encode("utf-8")) > MAX_SPEC_FILE_BYTES:
        raise FactorySpecError("spec_file_too_large", f"{context} exceeds size limit")
    normalized = raw.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    if not lines or lines[0].strip() != "---":
        raise FactorySpecError("missing_frontmatter",
                               f"{context} must begin with a '---' frontmatter fence")
    closing_index = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            closing_index = idx
            break
    if closing_index is None:
        raise FactorySpecError("unclosed_frontmatter",
                               f"{context} has no closing '---' frontmatter fence")
    header_text = "\n".join(lines[1:closing_index]).strip()
    frontmatter = parse_yaml_mapping(header_text, context=context) if header_text else {}
    body = "\n".join(lines[closing_index + 1:]).strip()
    return frontmatter, body


def _safe_relative_path(raw: str) -> PurePosixPath:
    if not isinstance(raw, str) or not raw or "\\" in raw or ":" in raw:
        raise FactorySpecError("invalid_spec_path", "factory paths must be relative POSIX paths")
    posix = PurePosixPath(raw)
    if posix.is_absolute() or any(part in {"", ".", ".."} for part in posix.parts):
        raise FactorySpecError("invalid_spec_path", "factory paths cannot escape the root")
    return posix


def _read_safe_text(root: Path, relative: str) -> str:
    rel = _safe_relative_path(relative)
    candidate = root.joinpath(*rel.parts)
    if candidate.is_symlink() or not candidate.is_file():
        raise FactorySpecError("missing_spec_file", f"missing or symlinked spec file: {relative}")
    resolved = candidate.resolve()
    root_resolved = root.resolve()
    if not resolved.is_relative_to(root_resolved):
        raise FactorySpecError("invalid_spec_path", f"path escapes factory root: {relative}")
    raw_bytes = resolved.read_bytes()
    if len(raw_bytes) > MAX_SPEC_FILE_BYTES:
        raise FactorySpecError("spec_file_too_large", f"file exceeds limit: {relative}")
    return raw_bytes.decode("utf-8")


def _validate_model_or_harness(obj: dict[str, Any], *, required: bool, context: str) -> None:
    has_model = "model" in obj and obj["model"] is not None
    has_harness = "harness" in obj and obj["harness"] is not None
    if has_model and has_harness:
        raise FactorySpecError("invalid_worker_model",
                               f"{context} cannot set both model and harness")
    if required and not has_model and not has_harness:
        raise FactorySpecError("missing_worker_model",
                               f"{context} must declare either model or harness")
    if has_harness:
        harness = obj["harness"]
        if not isinstance(harness, dict) or not isinstance(harness.get("type"), str):
            raise FactorySpecError("invalid_harness", f"{context} harness requires a type")
        model = harness.get("model")
        if not isinstance(model, str) or not model.strip():
            raise FactorySpecError("invalid_harness", f"{context} harness requires a model")
    elif has_model:
        model = obj["model"]
        if not isinstance(model, str) or not model.strip():
            raise FactorySpecError("invalid_model", f"{context} model must be a non-empty string")


def _validate_x_oryveta(ext: object) -> dict[str, Any]:
    """Validate Oryveta-specific runtime metadata under `x-oryveta`."""
    if ext is None:
        return {}
    if not isinstance(ext, dict):
        raise FactorySpecError("invalid_oryveta_extension", "x-oryveta must be a mapping")
    allowed = {"workflow", "provider", "read_paths", "write_paths", "checks", "limits"}
    unknown = set(ext) - allowed
    if unknown:
        raise FactorySpecError("invalid_oryveta_extension",
                               f"unsupported x-oryveta keys: {sorted(unknown)}")
    workflow = ext.get("workflow", "evolve")
    if workflow not in {"start_new", "evolve"}:
        raise FactorySpecError("invalid_oryveta_extension",
                               "x-oryveta.workflow must be start_new or evolve")
    provider = ext.get("provider")
    if provider is not None and provider not in {LOCAL_PROVIDER, GROQ_PROVIDER}:
        raise FactorySpecError("invalid_oryveta_extension",
                               "x-oryveta.provider must be ollama or groq")
    for list_key in ("read_paths", "write_paths"):
        if list_key in ext:
            items = ext[list_key]
            if not isinstance(items, list) or not all(isinstance(x, str) for x in items):
                raise FactorySpecError("invalid_oryveta_extension",
                                       f"x-oryveta.{list_key} must be a list of POSIX paths")
            for item in items:
                _safe_relative_path(item)
    return dict(ext)


@dataclass(frozen=True)
class WorkerDefinition:
    name: str
    role: str
    description: str
    prompt: str
    frontmatter: dict[str, Any]
    skills: tuple[str, ...] = ()


@dataclass(frozen=True)
class RunnerDefinition:
    name: str
    os_name: str
    docker_image: str | None
    config: dict[str, Any]


@dataclass(frozen=True)
class ScorerDefinition:
    slug: str
    name: str
    rubric: str
    passing_score: float
    sampling_rate: float


@dataclass(frozen=True)
class FactoryTree:
    name: str
    schema_version: str
    repositories: tuple[dict[str, Any], ...]
    worker_defaults: dict[str, Any]
    blueprint: dict[str, Any] | None
    workers: dict[str, WorkerDefinition]
    foreman: str
    stages: dict[str, str]
    runners: dict[str, RunnerDefinition]
    skills: tuple[str, ...]
    scorers: dict[str, ScorerDefinition]
    oryveta: dict[str, Any] = field(default_factory=dict)
    raw_factory: dict[str, Any] = field(default_factory=dict)


def _validate_blueprint(blueprint: object, foreman: str, workers: dict[str, WorkerDefinition],
                        root: Path) -> dict[str, Any]:
    if not isinstance(blueprint, dict):
        raise FactorySpecError("invalid_blueprint", "blueprint must be a mapping")
    if blueprint.get("worker") != foreman:
        raise FactorySpecError("invalid_blueprint",
                               "blueprint.worker must match the foreman worker")
    start = blueprint.get("start")
    if not isinstance(start, dict) or not isinstance(start.get("to"), str):
        raise FactorySpecError("invalid_blueprint", "blueprint.start.to is required")
    if start["to"] == "end":
        raise FactorySpecError("invalid_blueprint", "blueprint.start.to cannot target 'end'")
    stages = blueprint.get("stages")
    if not isinstance(stages, dict) or not stages:
        raise FactorySpecError("invalid_blueprint", "blueprint.stages must be non-empty")

    seen_names: set[str] = set()
    _validate_scope(stages, start["to"], workers, root, seen_names,
                    foreman=foreman, active_workers={foreman}, nested=False)
    return blueprint


def _stage_targets(stage_obj: dict[str, Any]) -> list[str]:
    to_val = stage_obj.get("to")
    if isinstance(to_val, str):
        return [to_val]
    if isinstance(to_val, list):
        targets: list[str] = []
        for edge in to_val:
            if not isinstance(edge, dict) or not isinstance(edge.get("stage"), str):
                raise FactorySpecError("invalid_blueprint",
                                       "conditional transition edges require a stage string")
            targets.append(edge["stage"])
        return targets
    raise FactorySpecError("invalid_blueprint", "each blueprint stage requires a 'to' target")


def _validate_scope(stages: dict[str, Any], start_target: str,
                    workers: dict[str, WorkerDefinition], root: Path,
                    seen_names: set[str], *, foreman: str,
                    active_workers: set[str], nested: bool = False) -> None:
    if start_target not in stages:
        raise FactorySpecError("invalid_blueprint",
                               f"start target '{start_target}' not found in stages")
    for stage_name, stage_obj in stages.items():
        if (not isinstance(stage_name, str) or stage_name in RESERVED_STAGE_NAMES
                or not STAGE_NAME_RE.fullmatch(stage_name)):
            raise FactorySpecError("invalid_blueprint", f"invalid stage name: {stage_name!r}")
        if stage_name in seen_names:
            raise FactorySpecError("invalid_blueprint",
                                   f"duplicate stage name across blueprint: {stage_name}")
        seen_names.add(stage_name)
        if not isinstance(stage_obj, dict):
            raise FactorySpecError("invalid_blueprint", f"stage '{stage_name}' must be a mapping")
        worker_name = stage_obj.get("worker")
        if not isinstance(worker_name, str) or worker_name not in workers:
            raise FactorySpecError("invalid_blueprint",
                                   f"stage '{stage_name}' names unknown worker {worker_name!r}")
        if nested and worker_name == foreman:
            raise FactorySpecError("invalid_blueprint",
                                   "foreman worker cannot be staffed inside a nested scope")
        if "stages" in stage_obj:
            if worker_name in active_workers:
                raise FactorySpecError("invalid_blueprint",
                                       f"cyclic worker containment on '{worker_name}'")
            nested_start = stage_obj.get("start")
            if not isinstance(nested_start, dict) or not isinstance(nested_start.get("to"), str):
                raise FactorySpecError("invalid_blueprint",
                                       f"nested scope '{stage_name}' requires start.to")
            _validate_scope(stage_obj["stages"], nested_start["to"], workers, root,
                            seen_names, foreman=foreman,
                            active_workers=active_workers | {worker_name}, nested=True)
        else:
            prompt = stage_obj.get("prompt")
            if isinstance(prompt, dict) and "file" in prompt:
                _read_safe_text(root, prompt["file"])
            elif not isinstance(prompt, str) or not prompt.strip():
                raise FactorySpecError("invalid_blueprint",
                                       f"leaf stage '{stage_name}' requires prompt or file")
        for target in _stage_targets(stage_obj):
            if target != "end" and target not in stages:
                raise FactorySpecError("invalid_blueprint",
                                       f"stage '{stage_name}' points to unknown target '{target}'")

    # Reachability BFS from start_target to 'end'
    queue = [start_target]
    visited: set[str] = set()
    reached_end = False
    while queue:
        current = queue.pop(0)
        if current in visited:
            continue
        visited.add(current)
        for target in _stage_targets(stages[current]):
            if target == "end":
                reached_end = True
            elif target not in visited:
                queue.append(target)
    if not reached_end:
        raise FactorySpecError("invalid_blueprint", "blueprint scope cannot reach 'end' from start")


def load_factory_tree(root: Path) -> FactoryTree:
    """Load and validate an Open Factory Spec v0.1 directory tree."""
    if not root.is_dir() or root.is_symlink():
        raise FactorySpecError("missing_factory_root", "factory root directory does not exist")
    factory_raw = _read_safe_text(root, "factory.yaml")
    factory = parse_yaml_mapping(factory_raw, context="factory.yaml")
    for required in ("schemaVersion", "name", "repositories", "workerDefaults"):
        if required not in factory:
            raise FactorySpecError("missing_factory_field",
                                   f"factory.yaml missing required field '{required}'")
    if str(factory["schemaVersion"]) != OPEN_FACTORY_SCHEMA_VERSION:
        raise FactorySpecError("unsupported_schema_version",
                               "factory.yaml schemaVersion must be '0.1'")
    if not isinstance(factory["name"], str) or not factory["name"].strip():
        raise FactorySpecError("invalid_factory_name", "factory.yaml name must be non-empty")
    repositories = factory["repositories"]
    if not isinstance(repositories, list) or not repositories:
        raise FactorySpecError("invalid_repositories",
                               "factory.yaml repositories must be a non-empty list")
    worker_defaults = factory["workerDefaults"]
    if not isinstance(worker_defaults, dict):
        raise FactorySpecError("invalid_worker_defaults", "workerDefaults must be a mapping")
    _validate_model_or_harness(worker_defaults, required=True, context="workerDefaults")
    oryveta_ext = _validate_x_oryveta(factory.get("x-oryveta"))

    # Runners
    runners: dict[str, RunnerDefinition] = {}
    runners_dir = root / "runners"
    if runners_dir.exists():
        if runners_dir.is_symlink() or not runners_dir.is_dir():
            raise FactorySpecError("invalid_runners_dir", "runners must be a real directory")
        for runner_file in sorted(runners_dir.glob("*.yaml")):
            slug = runner_file.stem
            cfg = parse_yaml_mapping(_read_safe_text(root, f"runners/{runner_file.name}"),
                                     context=runner_file.name)
            platform = cfg.get("platform") or {}
            if not isinstance(platform, dict):
                raise FactorySpecError("invalid_runner", f"runner '{slug}' platform invalid")
            os_name = platform.get("os", "linux")
            if os_name not in {"linux", "mac", "windows"}:
                raise FactorySpecError("invalid_runner", f"runner '{slug}' has unsupported OS")
            linux_cfg = platform.get("linux")
            docker_image = None
            if os_name == "linux":
                if not isinstance(linux_cfg, dict) or not isinstance(
                        linux_cfg.get("dockerImage"), str):
                    raise FactorySpecError("invalid_runner",
                                           f"linux runner '{slug}' requires platform.linux.dockerImage")
                docker_image = linux_cfg["dockerImage"]
            runners[slug] = RunnerDefinition(slug, os_name, docker_image, cfg)

    # Workers
    workers_dir = root / "workers"
    if not workers_dir.is_dir() or workers_dir.is_symlink():
        raise FactorySpecError("missing_workers", "factory tree requires a workers/ directory")
    workers: dict[str, WorkerDefinition] = {}
    foremen: list[str] = []
    has_blueprint = "blueprint" in factory and factory["blueprint"] is not None
    for entry in sorted(workers_dir.iterdir()):
        if entry.is_symlink() or not entry.is_dir():
            continue
        if not IDENTIFIER_RE.fullmatch(entry.name):
            raise FactorySpecError("invalid_worker_name", f"invalid worker dir: {entry.name}")
        fm, body = parse_frontmatter(_read_safe_text(root, f"workers/{entry.name}/worker.md"),
                                     context=f"workers/{entry.name}/worker.md")
        _validate_model_or_harness(fm, required=False, context=f"worker '{entry.name}'")
        role = fm.get("workerRole") or "custom"
        if role not in {"foreman", "custom"}:
            raise FactorySpecError("invalid_worker_role", f"invalid workerRole on '{entry.name}'")
        if role == "foreman":
            foremen.append(entry.name)
        if has_blueprint and "spawnableBy" in fm:
            raise FactorySpecError("invalid_worker_spawn",
                                   "spawnableBy is disallowed when factory.yaml declares a blueprint")
        runner_ref = fm.get("runner")
        if runner_ref is not None and runner_ref not in runners:
            raise FactorySpecError("missing_runner",
                                   f"worker '{entry.name}' references unknown runner '{runner_ref}'")
        worker_skills_dir = entry / "skills"
        worker_skills = tuple(
            p.relative_to(root).as_posix()
            for p in sorted(worker_skills_dir.rglob("SKILL.md"))
        ) if worker_skills_dir.is_dir() else ()
        workers[entry.name] = WorkerDefinition(
            name=entry.name, role=role, description=str(fm.get("description") or ""),
            prompt=body, frontmatter=fm, skills=worker_skills,
        )
    if not workers:
        raise FactorySpecError("missing_workers", "factory tree must declare at least one worker")
    if len(foremen) != 1:
        raise FactorySpecError("invalid_foreman_count",
                               "factory tree must declare exactly one worker with workerRole: foreman")
    foreman = foremen[0]

    # Validate spawnableBy targets when no blueprint
    if not has_blueprint:
        for w in workers.values():
            spawn = w.frontmatter.get("spawnableBy")
            if spawn is not None:
                if not isinstance(spawn, list) or any(s not in workers for s in spawn):
                    raise FactorySpecError("invalid_worker_spawn",
                                           f"worker '{w.name}' spawnableBy names unknown worker")

    blueprint = None
    if has_blueprint:
        blueprint = _validate_blueprint(factory["blueprint"], foreman, workers, root)

    # Stages directory (optional raw prompt markdown files)
    stages: dict[str, str] = {}
    stages_dir = root / "stages"
    if stages_dir.is_dir() and not stages_dir.is_symlink():
        for stage_file in sorted(stages_dir.glob("*.md")):
            stages[stage_file.stem] = _read_safe_text(root, f"stages/{stage_file.name}")

    # Shared skills
    skills_dir = root / "skills"
    skills = tuple(
        p.relative_to(root).as_posix()
        for p in sorted(skills_dir.rglob("SKILL.md"))
    ) if skills_dir.is_dir() else ()

    # Scorers
    scorers: dict[str, ScorerDefinition] = {}
    scorers_dir = root / "scorers"
    if scorers_dir.is_dir() and not scorers_dir.is_symlink():
        seen_scorer_names: set[str] = set()
        for entry in sorted(scorers_dir.iterdir()):
            if entry.is_symlink() or not entry.is_dir():
                continue
            fm, body = parse_frontmatter(_read_safe_text(root, f"scorers/{entry.name}/scorer.md"),
                                         context=f"scorers/{entry.name}/scorer.md")
            if not body:
                raise FactorySpecError("empty_scorer_rubric",
                                       f"scorer '{entry.name}' must have a non-empty rubric body")
            scorer_name = fm.get("name")
            if not isinstance(scorer_name, str) or not scorer_name.strip():
                raise FactorySpecError("invalid_scorer", f"scorer '{entry.name}' requires name")
            if scorer_name in seen_scorer_names:
                raise FactorySpecError("duplicate_scorer", f"duplicate scorer name: {scorer_name}")
            seen_scorer_names.add(scorer_name)
            passing = float(fm.get("passingScore", 1.0))
            rate = float(fm.get("samplingRate", 100))
            if not 0.0 <= rate <= 100.0:
                raise FactorySpecError("invalid_scorer", "samplingRate must be in [0, 100]")
            labels = fm.get("labels")
            if not isinstance(labels, list) or len(labels) < 2:
                raise FactorySpecError("invalid_scorer", "scorer requires at least 2 labels")
            scorers[entry.name] = ScorerDefinition(
                slug=entry.name, name=scorer_name, rubric=body,
                passing_score=passing, sampling_rate=rate,
            )

    return FactoryTree(
        name=factory["name"], schema_version=OPEN_FACTORY_SCHEMA_VERSION,
        repositories=tuple(repositories), worker_defaults=worker_defaults,
        blueprint=blueprint, workers=workers, foreman=foreman, stages=stages,
        runners=runners, skills=skills, scorers=scorers, oryveta=oryveta_ext,
        raw_factory=factory,
    )


def _model_string(provider: str, model: str) -> str:
    if provider == GROQ_PROVIDER and model not in GROQ_MODELS:
        raise FactorySpecError("invalid_model", f"unsupported Groq model: {model}")
    return model


def default_start_new_factory(name: str, brief: str, blueprint_kind: str = "python-api", *,
                              provider: str = GROQ_PROVIDER,
                              model: str = "openai/gpt-oss-20b") -> dict[str, str]:
    """Generate a portable Open Factory Spec v0.1 tree for building a new project."""
    selected_model = _model_string(provider, model)
    factory_doc = {
        "schemaVersion": "0.1",
        "name": name,
        "repositories": [{"owner": "local", "name": "workspace"}],
        "workerDefaults": {
            "model": selected_model,
            "runner": "sandbox",
            "networkPolicy": {},
        },
        "x-oryveta": {
            "workflow": "start_new",
            "provider": provider,
            "read_paths": ["README.md", "oryveta.json", "app/main.py", "tests/test_api.py"],
            "write_paths": ["README.md", "app/main.py", "tests/test_api.py"],
        },
        "blueprint": {
            "worker": "foreman",
            "start": {"to": "spec"},
            "stages": {
                "spec": {
                    "worker": "builder",
                    "prompt": {"file": "stages/spec.md"},
                    "to": "implement",
                },
                "implement": {
                    "worker": "builder",
                    "prompt": {"file": "stages/implement.md"},
                    "gates": {
                        "review_candidate": {
                            "prompt": "Review generated implementation and test evidence.",
                            "outputs": "approved or revise",
                        },
                    },
                    "to": [
                        {"stage": "handoff", "when": "Candidate tests pass and gate approved."},
                        {"stage": "implement", "when": "Rework requested by gate."},
                    ],
                },
                "handoff": {
                    "worker": "foreman",
                    "prompt": "Summarize verified starter build, patch, and check results.",
                    "to": "end",
                },
            },
        },
    }
    return {
        "factory.yaml": yaml.safe_dump(factory_doc, sort_keys=False),
        "workers/foreman/worker.md": (
            "---\nworkerRole: foreman\n"
            "description: Orchestrates Start New builds and enforces verification gates.\n---\n"
            f"Route Start New delivery for {name!r} ({blueprint_kind}). Never skip verification.\n"
        ),
        "workers/builder/worker.md": (
            "---\n"
            "description: Implements application logic and tests inside the scoped workspace.\n---\n"
            f"Implement the requested brief cleanly:\n\n{brief}\n"
        ),
        "stages/spec.md": "Translate the project brief into concrete files, endpoints, and tests.\n",
        "stages/implement.md": "Apply minimal, tested edits inside write_paths and run pytest.\n",
        "runners/sandbox.yaml": yaml.safe_dump({
            "platform": {
                "os": "linux",
                "linux": {"dockerImage": "python:3.12-slim"},
            },
        }, sort_keys=False),
        "scorers/quality/scorer.md": (
            "---\nname: Verification Quality\nscopeMode: task\npassingScore: 1.0\n"
            "labels:\n  - value: pass\n    score: 1.0\n  - value: fail\n    score: 0.0\n---\n"
            "Score 1.0 only when independent verification passes after edits.\n"
        ),
    }


def default_evolve_factory(repo_url: str, goal: str, *,
                           provider: str = GROQ_PROVIDER,
                           model: str = "openai/gpt-oss-20b") -> dict[str, str]:
    """Generate a portable Open Factory Spec v0.1 tree for evolving an existing repository."""
    selected_model = _model_string(provider, model)
    parts = [p for p in repo_url.rstrip("/").split("/") if p]
    owner = parts[-2] if len(parts) >= 2 else "owner"
    repo_name = parts[-1].removesuffix(".git") if parts else "repo"
    factory_doc = {
        "schemaVersion": "0.1",
        "name": f"{owner}/{repo_name}",
        "repositories": [{"owner": owner, "name": repo_name}],
        "workerDefaults": {
            "model": selected_model,
            "runner": "sandbox",
            "networkPolicy": {},
        },
        "x-oryveta": {
            "workflow": "evolve",
            "provider": provider,
        },
        "blueprint": {
            "worker": "foreman",
            "start": {"to": "reproduce"},
            "stages": {
                "reproduce": {
                    "worker": "repairer",
                    "prompt": {"file": "stages/reproduce.md"},
                    "to": "implement",
                },
                "implement": {
                    "worker": "repairer",
                    "prompt": {"file": "stages/implement.md"},
                    "gates": {
                        "human_approval": {
                            "prompt": "Approve exact candidate archive after verification.",
                            "outputs": "approved or rejected",
                        },
                    },
                    "to": "handoff",
                },
                "handoff": {
                    "worker": "foreman",
                    "prompt": "Deliver verified diff, baseline proof, and candidate digest.",
                    "to": "end",
                },
            },
        },
    }
    return {
        "factory.yaml": yaml.safe_dump(factory_doc, sort_keys=False),
        "workers/foreman/worker.md": (
            "---\nworkerRole: foreman\n"
            "description: Routes Evolve repairs through baseline reproduction and verification.\n---\n"
            f"Coordinate Evolve task for {owner}/{repo_name}.\n"
        ),
        "workers/repairer/worker.md": (
            "---\n"
            "description: Produces minimal, SHA-guarded patches inside allowed write paths.\n---\n"
            f"Goal:\n\n{goal}\n"
        ),
        "stages/reproduce.md": "Confirm baseline failure and preservation tests before editing.\n",
        "stages/implement.md": "Apply minimal patch within write_paths and re-verify in Docker.\n",
        "runners/sandbox.yaml": yaml.safe_dump({
            "platform": {
                "os": "linux",
                "linux": {"dockerImage": "python:3.12-slim"},
            },
        }, sort_keys=False),
        "scorers/quality/scorer.md": (
            "---\nname: Evolve Verification\nscopeMode: task\npassingScore: 1.0\n"
            "labels:\n  - value: pass\n    score: 1.0\n  - value: fail\n    score: 0.0\n---\n"
            "Score 1.0 when baseline defect reproduced and all final checks pass.\n"
        ),
    }


def write_factory_tree(root: Path, files: dict[str, str]) -> None:
    """Safely materialize an Open Factory Spec file map inside a clean directory."""
    root_resolved = root.resolve()
    root_resolved.mkdir(parents=True, exist_ok=True)
    if len(files) > MAX_TREE_FILES:
        raise FactorySpecError("too_many_files", "factory tree exceeds maximum file count")
    for rel, content in files.items():
        posix = _safe_relative_path(rel)
        target = root_resolved.joinpath(*posix.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.resolve().is_relative_to(root_resolved):
            raise FactorySpecError("invalid_spec_path", f"unsafe output path: {rel}")
        target.write_text(content, encoding="utf-8")
