"""Tests for Open Factory Spec v0.1 loader, validator, and starter generators."""
from __future__ import annotations

import pytest

from oryveta_engine.coding_contract import LOCAL_PROVIDER
from oryveta_engine.factory_spec import (
    FactorySpecError,
    default_evolve_factory,
    default_start_new_factory,
    load_factory_tree,
    parse_frontmatter,
    parse_yaml_mapping,
    write_factory_tree,
)


def test_default_start_new_and_evolve_trees_roundtrip(tmp_path):
    start_root = tmp_path / "start"
    write_factory_tree(
        start_root,
        default_start_new_factory("Invoice API", "Track invoices in SQLite"),
    )
    tree = load_factory_tree(start_root)
    assert tree.name == "Invoice API"
    assert tree.foreman == "foreman"
    assert tree.oryveta["workflow"] == "start_new"
    assert "sandbox" in tree.runners
    assert "quality" in tree.scorers
    assert tree.stages["spec"]

    evolve_root = tmp_path / "evolve"
    write_factory_tree(
        evolve_root,
        default_evolve_factory(
            "https://github.com/org/billing",
            "Fix rounding bug",
            provider=LOCAL_PROVIDER,
            model="qwen2.5-coder:1.5b",
        ),
    )
    evolve_tree = load_factory_tree(evolve_root)
    assert evolve_tree.name == "org/billing"
    assert evolve_tree.oryveta["workflow"] == "evolve"
    assert evolve_tree.oryveta["provider"] == LOCAL_PROVIDER


def test_yaml_and_frontmatter_reject_malformed_inputs():
    with pytest.raises(FactorySpecError, match="duplicate"):
        parse_yaml_mapping("name: a\nname: b\n")
    with pytest.raises(FactorySpecError, match="mapping"):
        parse_yaml_mapping("- just\n- a\n- list\n")
    with pytest.raises(FactorySpecError, match="YAML"):
        parse_yaml_mapping("key: [unclosed")
    with pytest.raises(FactorySpecError, match="frontmatter"):
        parse_frontmatter("no fence")
    with pytest.raises(FactorySpecError, match="closing"):
        parse_frontmatter("---\nworkerRole: foreman\n")
    fm, body = parse_frontmatter("---\n---\nHello\r\nWorld\r")
    assert fm == {}
    assert body == "Hello\nWorld"


def test_factory_validation_rejects_invalid_foreman_blueprint_and_paths(tmp_path):
    files = default_start_new_factory("Demo", "Build a small API")
    root = tmp_path / "bad_foreman"
    bad_foreman = dict(files)
    bad_foreman["workers/foreman/worker.md"] = "---\nworkerRole: custom\n---\nNo foreman\n"
    write_factory_tree(root, bad_foreman)
    with pytest.raises(FactorySpecError, match="foreman"):
        load_factory_tree(root)

    bad_bp = dict(files)
    bad_bp["factory.yaml"] = files["factory.yaml"].replace("to: spec", "to: end")
    bp_root = tmp_path / "bad_bp"
    write_factory_tree(bp_root, bad_bp)
    with pytest.raises(FactorySpecError, match="end"):
        load_factory_tree(bp_root)

    with pytest.raises(FactorySpecError, match="escape"):
        write_factory_tree(tmp_path / "escape", {"../outside.txt": "nope"})

    bad_ext = dict(files)
    bad_ext["factory.yaml"] = files["factory.yaml"].replace(
        "workflow: start_new", "workflow: start_new\n  unknown_flag: true",
    )
    ext_root = tmp_path / "bad_ext"
    write_factory_tree(ext_root, bad_ext)
    with pytest.raises(FactorySpecError, match="x-oryveta"):
        load_factory_tree(ext_root)


def test_factory_rejects_both_model_and_harness_and_bad_runner(tmp_path):
    files = default_start_new_factory("Demo", "Build a small API")
    files["workers/builder/worker.md"] = (
        "---\nmodel: gpt\nharness:\n  type: opencode\n  model: gpt\n---\nConflict\n"
    )
    root = tmp_path / "conflict"
    write_factory_tree(root, files)
    with pytest.raises(FactorySpecError, match="both model and harness"):
        load_factory_tree(root)

    files2 = default_start_new_factory("Demo", "Build a small API")
    files2["runners/sandbox.yaml"] = "platform:\n  os: linux\n"
    root2 = tmp_path / "bad_runner"
    write_factory_tree(root2, files2)
    with pytest.raises(FactorySpecError, match="dockerImage"):
        load_factory_tree(root2)


def test_factory_spec_harness_skills_nested_blueprint_and_edge_errors(tmp_path):
    # Valid tree with harness, skills, nested scope, and spawnableBy-free blueprint
    files = default_start_new_factory("Nested", "Nested test")
    files["skills/shared/SKILL.md"] = "---\nname: shared\n---\nShared skill\n"
    files["workers/builder/skills/local/SKILL.md"] = "---\nname: local\n---\nLocal skill\n"
    files["workers/helper/worker.md"] = (
        "---\nharness:\n  type: opencode\n  model: openai/gpt-oss-20b\n---\nHelper\n"
    )
    files["factory.yaml"] = (
        "schemaVersion: '0.1'\n"
        "name: Nested\n"
        "repositories:\n  - owner: org\n    name: repo\n"
        "workerDefaults:\n  harness:\n    type: opencode\n    model: openai/gpt-oss-20b\n"
        "blueprint:\n"
        "  worker: foreman\n"
        "  start:\n    to: nested\n"
        "  stages:\n"
        "    nested:\n"
        "      worker: builder\n"
        "      start:\n        to: inner\n"
        "      stages:\n"
        "        inner:\n"
        "          worker: helper\n"
        "          prompt: Do inner step\n"
        "          to: end\n"
        "      to: end\n"
    )
    root = tmp_path / "nested_ok"
    write_factory_tree(root, files)
    tree = load_factory_tree(root)
    assert "skills/shared/SKILL.md" in tree.skills
    assert "workers/builder/skills/local/SKILL.md" in tree.workers["builder"].skills

    # Rejects missing factory.yaml, wrong schemaVersion, cyclic containment, bad scorer
    with pytest.raises(FactorySpecError):
        load_factory_tree(tmp_path / "missing_dir")

    bad_ver = dict(files)
    bad_ver["factory.yaml"] = files["factory.yaml"].replace("'0.1'", "'9.9'")
    write_factory_tree(tmp_path / "bad_ver", bad_ver)
    with pytest.raises(FactorySpecError, match="schemaVersion"):
        load_factory_tree(tmp_path / "bad_ver")

    cyclic = dict(files)
    cyclic["factory.yaml"] = files["factory.yaml"].replace(
        "          worker: helper", "          worker: foreman",
    )
    write_factory_tree(tmp_path / "cyclic", cyclic)
    with pytest.raises(FactorySpecError, match="nested scope"):
        load_factory_tree(tmp_path / "cyclic")

    # Also test nested scope containment cycle (builder -> inner_scope staffed by builder)
    scope_cycle = dict(files)
    scope_cycle["factory.yaml"] = (
        "schemaVersion: '0.1'\nname: Cycle\n"
        "repositories:\n  - owner: org\n    name: repo\n"
        "workerDefaults:\n  model: openai/gpt-oss-20b\n"
        "blueprint:\n  worker: foreman\n  start:\n    to: outer\n"
        "  stages:\n    outer:\n      worker: builder\n      start:\n        to: inner\n"
        "      stages:\n        inner:\n          worker: builder\n"
        "          start:\n            to: leaf\n"
        "          stages:\n            leaf:\n              worker: helper\n"
        "              prompt: work\n              to: end\n"
        "          to: end\n      to: end\n"
    )
    write_factory_tree(tmp_path / "scope_cycle", scope_cycle)
    with pytest.raises(FactorySpecError, match="cyclic"):
        load_factory_tree(tmp_path / "scope_cycle")

    # Missing required fields, missing runner ref, duplicate scorer, empty rubric
    for bad_yaml in (
        "schemaVersion: '0.1'\nname: MissingRepos\n",
        "schemaVersion: '0.1'\nname: ''\nrepositories: [a]\nworkerDefaults:\n  model: m\n",
        "schemaVersion: '0.1'\nname: EmptyRepos\nrepositories: []\nworkerDefaults:\n  model: m\n",
    ):
        bad_dir = tmp_path / f"bad_{abs(hash(bad_yaml))}"
        write_factory_tree(bad_dir, {"factory.yaml": bad_yaml, "workers/foreman/worker.md": "---\nworkerRole: foreman\n---\nhi"})
        with pytest.raises(FactorySpecError):
            load_factory_tree(bad_dir)

    bad_runner_ref = dict(files)
    bad_runner_ref["workers/helper/worker.md"] = "---\nrunner: missing-runner\n---\nHelper\n"
    write_factory_tree(tmp_path / "bad_runner_ref", bad_runner_ref)
    with pytest.raises(FactorySpecError, match="unknown runner"):
        load_factory_tree(tmp_path / "bad_runner_ref")

    empty_rubric = dict(files)
    empty_rubric["scorers/quality/scorer.md"] = "---\nname: Q\n---\n"
    write_factory_tree(tmp_path / "empty_rubric", empty_rubric)
    with pytest.raises(FactorySpecError, match="rubric"):
        load_factory_tree(tmp_path / "empty_rubric")

    unreachable = dict(files)
    unreachable["factory.yaml"] = (
        "schemaVersion: '0.1'\nname: Unreach\n"
        "repositories:\n  - owner: org\n    name: repo\n"
        "workerDefaults:\n  model: openai/gpt-oss-20b\n"
        "blueprint:\n  worker: foreman\n  start:\n    to: loop\n"
        "  stages:\n    loop:\n      worker: builder\n      prompt: spin\n      to: loop\n"
    )
    write_factory_tree(tmp_path / "unreach", unreachable)
    with pytest.raises(FactorySpecError, match="end"):
        load_factory_tree(tmp_path / "unreach")

    bad_scorer = dict(files)
    bad_scorer["scorers/quality/scorer.md"] = "---\nname: Q\nsamplingRate: 150\n---\nRubric\n"
    write_factory_tree(tmp_path / "bad_scorer", bad_scorer)
    with pytest.raises(FactorySpecError, match="samplingRate"):
        load_factory_tree(tmp_path / "bad_scorer")

    no_bp_files = default_start_new_factory("NoBP", "No blueprint")
    no_bp_files["factory.yaml"] = (
        "schemaVersion: '0.1'\n"
        "name: NoBP\n"
        "repositories:\n  - owner: org\n    name: repo\n"
        "workerDefaults:\n  model: openai/gpt-oss-20b\n"
    )
    no_bp_files["workers/builder/worker.md"] = (
        "---\nspawnableBy: [missing-worker]\n---\nBody\n"
    )
    write_factory_tree(tmp_path / "bad_spawn", no_bp_files)
    with pytest.raises(FactorySpecError, match="spawnableBy"):
        load_factory_tree(tmp_path / "bad_spawn")

    no_bp_ok = dict(no_bp_files)
    no_bp_ok["workers/builder/worker.md"] = "---\nspawnableBy: [foreman]\n---\nBody\n"
    write_factory_tree(tmp_path / "ok_spawn", no_bp_ok)
    assert load_factory_tree(tmp_path / "ok_spawn").foreman == "foreman"

