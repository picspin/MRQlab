import os
from pathlib import Path
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]


def git(repo, *args, check=True):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({"GIT_CONFIG_NOSYSTEM": "1", "HOME": str(repo), "MRQLAB_PYTHON": sys.executable})
    return subprocess.run(["git", *args], cwd=repo, env=env, text=True,
                          capture_output=True, check=check)


def test_precommit_hook_checks_staged_diff_and_reports_affected_areas(tmp_path):
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.name", "Test")
    git(tmp_path, "config", "user.email", "test@example.invalid")
    (tmp_path / "scripts").mkdir()
    (tmp_path / ".githooks").mkdir()
    shutil.copy(ROOT / "scripts" / "check_staged.py", tmp_path / "scripts")
    shutil.copytree(ROOT / "tools" / "validation", tmp_path / "tools" / "validation")
    shutil.copy(ROOT / ".githooks" / "pre-commit", tmp_path / ".githooks")
    (tmp_path / ".githooks" / "pre-commit").chmod(0o755)
    git(tmp_path, "config", "core.hooksPath", ".githooks")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_smoke.py").write_text("def test_pass():\n    assert True\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "seed", "--no-verify")
    path = tmp_path / "packages" / "mrqlab_experiment" / "example.py"
    path.parent.mkdir(parents=True)
    path.write_text("value = 1\n")
    git(tmp_path, "add", str(path))
    ok = git(tmp_path, "commit", "-qm", "valid")
    assert "clinical/experiment" in ok.stderr
    path.write_text("value = 2  \n")
    git(tmp_path, "add", str(path))
    rejected = git(tmp_path, "commit", "-qm", "invalid", check=False)
    assert rejected.returncode != 0
    assert "trailing whitespace" in rejected.stderr


def test_diff_checklist_runs_review_gate_as_validation_tooling(tmp_path):
    """The independent review gate cannot be bypassed by diff classification."""
    scripts = tmp_path / "scripts"
    tools = tmp_path / "tools" / "validation"
    scripts.mkdir(parents=True)
    tools.mkdir(parents=True)
    shutil.copy(ROOT / "scripts" / "verify_milestone_b_review_gates.sh", scripts)
    shutil.copy(ROOT / "tools" / "validation" / "diff_checklist.py", tools)
    target = scripts / "verify_milestone_b_review_gates.sh"
    target.chmod(0o755)

    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.name", "Test")
    git(tmp_path, "config", "user.email", "test@example.invalid")
    (tmp_path / ".gitignore").write_text(".pi/workspace/\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_diff_checklist.py").write_text(
        "def test_validation_surface_smoke():\n    assert True\n"
    )
    (tools / "shadow_walkthrough.py").write_text("raise SystemExit(0)\n")
    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname = 'smoke'\nversion = '0'\n"
        "[project.optional-dependencies]\n"
        "dev = ['hypothesis==6.170.17', 'packaging>=23']\n"
    )
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "seed", "--no-verify")
    target.write_text(target.read_text() + "\n# staged mutation\n")
    git(tmp_path, "add", str(target))

    result = subprocess.run(
        [sys.executable, "tools/validation/diff_checklist.py", "--staged", "--check", "--run"],
        cwd=tmp_path,
        text=True,
        capture_output=True,
        env={**os.environ, "MRQLAB_PYTHON": sys.executable},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "surface: validation-tooling" in result.stdout
    assert "bash scripts/verify_milestone_b_review_gates.sh" in result.stdout
    assert "all triggered checks passed" in result.stdout
