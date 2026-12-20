"""Repository hygiene tests: pytest collection, pyproject.toml, and .gitattributes."""
from pathlib import Path
import subprocess
import sys


def test_pytest_collect_only_without_path_succeeds():
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "import file mismatch" not in (proc.stdout + proc.stderr)


def test_pyproject_configures_testpaths():
    pyproject = Path("pyproject.toml")
    assert pyproject.exists(), "pyproject.toml is missing"
    text = pyproject.read_text(encoding="utf-8")
    assert 'testpaths = ["tests"]' in text


def test_gitattributes_enforces_lf_on_sql():
    ga = Path(".gitattributes")
    assert ga.exists(), ".gitattributes is missing"
    assert "*.sql text eol=lf" in ga.read_text(encoding="utf-8")
