from oryveta_engine.analysis import analyze_repository

MISSING_TESTS = "No conventional test directory"
TEST_FILE = "def test_ok():\n    assert True\n"


def _finding_titles(result):
    return {finding["title"] for finding in result["findings"]}


def _with_test_file(root, relative="testing/test_unit.py"):
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(TEST_FILE, encoding="utf-8")
    return root


def test_analysis_evidence(tmp_path):
    (tmp_path / 'main.py').write_text('import math\n\ndef _unused():\n    return 1\n\ntry:\n    pass\nexcept:\n    pass\n',encoding='utf-8')
    summary = analyze_repository(tmp_path)
    titles = {finding['title'] for finding in summary['findings']}
    assert 'Bare except' in titles
    assert 'Possibly unused private function' in titles
    assert 'Possibly unused import' in titles
    assert 'Missing README' in titles
    assert summary['summary']['source_files_analyzed'] == 1
    assert len(summary['summary']['input_fingerprint_sha256']) == 64


def test_analysis_does_not_call_repo_code(tmp_path):
    (tmp_path/'crash.py').write_text('raise RuntimeError("should not execute")',encoding='utf8')
    assert analyze_repository(tmp_path)['summary']['source_files_analyzed']==1


def test_fingerprint_detects_changes_beyond_first_thousand_bytes(tmp_path):
    source = tmp_path / "main.py"
    source.write_text("#" * 1200 + "\nx = 1\n", encoding="utf-8")
    before = analyze_repository(tmp_path)["summary"]["input_fingerprint_sha256"]
    source.write_text("#" * 1200 + "\nx = 2\n", encoding="utf-8")
    after = analyze_repository(tmp_path)["summary"]["input_fingerprint_sha256"]
    assert before != after


def test_python_security_findings_are_ast_aware(tmp_path):
    (tmp_path / "code.py").write_text(
        '# shell=True and eval("evil") are comments\n'
        'doc = "eval(1); shell=True"\n'
        'import subprocess\n'
        'subprocess.run(["echo", "ok"], shell=True)\n'
        'value = eval("1+1")\n',
        encoding="utf-8",
    )
    result = analyze_repository(tmp_path)
    title_lines = [(f["title"], f["line"]) for f in result["findings"]
                   if f["title"] in {"Dynamic code execution", "Shell invocation"}]
    assert sorted(title_lines) == [("Dynamic code execution", 5), ("Shell invocation", 4)]


def test_detects_react_typescript_and_python_frameworks_without_execution(tmp_path):
    (tmp_path / "package.json").write_text(
        '{"dependencies":{"react":"^19","next":"^15"},'
        '"devDependencies":{"typescript":"5","vitest":"2"},'
        '"scripts":{"test":"vitest run"}}',
        encoding="utf-8",
    )
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname="service"\nversion="0.1"\n'
        'dependencies=["fastapi>=0.100","pytest>=8"]\n',
        encoding="utf-8",
    )
    (tmp_path / "app.tsx").write_text("export const App = () => null;", encoding="utf-8")
    (tmp_path / "service.py").write_text("def run(): return True\n", encoding="utf-8")
    output = analyze_repository(tmp_path)["summary"]
    assert output["language"] == "Mixed"
    assert set(output["technology"]["frameworks_and_tools"]) >= {
        "React", "Next.js", "TypeScript", "Vitest", "FastAPI", "pytest"
    }
    assert "package.json" in output["technology"]["manifests"]
    assert "pyproject.toml" in output["technology"]["manifests"]
    assert len(output["input_fingerprint_sha256"]) == 64
    before = output["input_fingerprint_sha256"]
    (tmp_path / "package.json").write_text('{"dependencies":{}}', encoding="utf-8")
    assert analyze_repository(tmp_path)["summary"]["input_fingerprint_sha256"] != before


def test_truncation_is_reported_not_silently_hidden(tmp_path):
    (tmp_path / "large.py").write_text("# TODO\n" * 450, encoding="utf-8")
    result = analyze_repository(tmp_path)
    assert result["summary"]["findings_count"] > len(result["findings"])
    assert result["summary"]["findings_truncated"] is True
    assert result["summary"]["findings_returned"] == 400


def test_repository_profile_is_reproducible_independent_of_directory_creation_order(tmp_path):
    first = tmp_path / "a"
    second = tmp_path / "b"
    first.mkdir()
    second.mkdir()
    for folder, order in ((first, ("a", "b")), (second, ("b", "a"))):
        for name in order:
            (folder / f"{name}.py").write_text(f"{name} = 1\n", encoding="utf-8")
    first_result = analyze_repository(first)["summary"]
    second_result = analyze_repository(second)["summary"]
    assert first_result["input_fingerprint_sha256"] == second_result["input_fingerprint_sha256"]
    assert first_result["language"] == "Python"


def test_configured_pytest_test_root_replaces_the_missing_test_directory_warning(tmp_path):
    _with_test_file(tmp_path)
    (tmp_path / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\ntestpaths = ["testing"]\n', encoding="utf-8")
    result = analyze_repository(tmp_path)
    technology = result["summary"]["technology"]
    assert MISSING_TESTS not in _finding_titles(result)
    assert technology["test_directory_present"] is True
    assert technology["configured_test_roots"] == ["testing"]
    assert technology["conventional_test_directories"] == []


def test_configured_test_roots_are_read_from_every_supported_pytest_config_file(tmp_path):
    cases = {
        "pytest.ini": "[pytest]\ntestpaths = testing checks\n",
        "tox.ini": "[pytest]\ntestpaths =\n    testing\n    checks\n",
        "setup.cfg": "[tool:pytest]\ntestpaths = testing checks\n",
    }
    for name, body in cases.items():
        root = _with_test_file(tmp_path / name.replace(".", "-"))
        (root / name).write_text(body, encoding="utf-8")
        result = analyze_repository(root)
        technology = result["summary"]["technology"]
        # `checks` is declared but absent, so only the real directory counts.
        assert technology["configured_test_roots"] == ["testing"], name
        assert technology["test_directory_present"] is True, name
        assert MISSING_TESTS not in _finding_titles(result), name


def test_declared_test_file_counts_but_a_declared_missing_root_does_not(tmp_path):
    selected = _with_test_file(tmp_path / "selected-file", "qa/test_api.py")
    (selected / "pytest.ini").write_text("[pytest]\ntestpaths = qa/test_api.py\n", encoding="utf-8")
    accepted = analyze_repository(selected)["summary"]["technology"]
    assert accepted["configured_test_roots"] == ["qa/test_api.py"]
    assert accepted["test_directory_present"] is True

    declared_only = tmp_path / "declared-only"
    declared_only.mkdir()
    (declared_only / "service.py").write_text("value = 1\n", encoding="utf-8")
    (declared_only / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\ntestpaths = ["testing"]\n', encoding="utf-8")
    result = analyze_repository(declared_only)
    technology = result["summary"]["technology"]
    assert technology["configured_test_roots"] == []
    assert technology["test_directory_present"] is False
    assert MISSING_TESTS in _finding_titles(result)


def test_configured_roots_cannot_credit_paths_outside_the_snapshot(tmp_path):
    outside = tmp_path / "outside" / "tests"
    outside.mkdir(parents=True)
    (outside / "test_host.py").write_text(TEST_FILE, encoding="utf-8")
    root = tmp_path / "repo"
    root.mkdir()
    (root / "linked").symlink_to(outside, target_is_directory=True)
    (root / "escape").symlink_to(outside.parent, target_is_directory=True)
    (root / "pytest.ini").write_text(
        "[pytest]\ntestpaths =\n"
        "    ../outside/tests\n"
        "    /etc\n"
        "    linked\n"
        "    escape/tests\n"
        "    invalid\x00path\n"
        "    testing/*\n",
        encoding="utf-8")
    result = analyze_repository(root)
    technology = result["summary"]["technology"]
    assert technology["configured_test_roots"] == []
    assert technology["test_directory_present"] is False
    assert MISSING_TESTS in _finding_titles(result)


def test_malformed_or_unrelated_pytest_configuration_never_credits_a_test_root(tmp_path):
    cases = {
        "broken-toml": ("pyproject.toml", "[tool.pytest.ini_options\ntestpaths = ['testing']\n"),
        "headerless-ini": ("pytest.ini", "testpaths = testing\n"),
        "wrong-value-type": ("pyproject.toml", "[tool.pytest.ini_options]\ntestpaths = 7\n"),
        "unrelated-section": ("tox.ini", "[testenv]\ntestpaths = testing\n"),
    }
    for label, (name, body) in cases.items():
        root = _with_test_file(tmp_path / label)
        (root / name).write_text(body, encoding="utf-8")
        result = analyze_repository(root)
        technology = result["summary"]["technology"]
        assert technology["configured_test_roots"] == [], label
        assert technology["test_directory_present"] is False, label
        assert MISSING_TESTS in _finding_titles(result), label


def test_conventional_test_directory_remains_the_recorded_evidence(tmp_path):
    _with_test_file(tmp_path, "tests/test_unit.py")
    result = analyze_repository(tmp_path)
    technology = result["summary"]["technology"]
    assert technology["conventional_test_directories"] == ["tests"]
    assert technology["configured_test_roots"] == []
    assert technology["test_directory_present"] is True
    assert MISSING_TESTS not in _finding_titles(result)


def test_a_file_named_tests_is_not_recorded_as_a_test_directory(tmp_path):
    (tmp_path / "tests").write_text("not a directory\n", encoding="utf-8")
    result = analyze_repository(tmp_path)
    technology = result["summary"]["technology"]
    assert technology["test_directory_present"] is False
    assert MISSING_TESTS in _finding_titles(result)


def test_pytest_configuration_changes_invalidate_the_analysis_fingerprint(tmp_path):
    _with_test_file(tmp_path)
    config = tmp_path / "pytest.ini"
    config.write_text("[pytest]\ntestpaths = absent\n", encoding="utf-8")
    before = analyze_repository(tmp_path)["summary"]
    config.write_text("[pytest]\ntestpaths = testing\n", encoding="utf-8")
    after = analyze_repository(tmp_path)["summary"]
    assert before["technology"]["test_directory_present"] is False
    assert after["technology"]["test_directory_present"] is True
    assert before["input_fingerprint_sha256"] != after["input_fingerprint_sha256"]
