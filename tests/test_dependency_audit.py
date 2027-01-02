"""Every dependency lock must pass a complete audit."""
import json
import subprocess

import pytest

from scripts import audit_dependencies

ADVISORY = {"id": "CVE-2026-137940", "fix_versions": []}


def report(monkeypatch, vulns, *, version="13.0.0", code=1):
    package = {"name": "pillow", "version": version, "vulns": vulns}
    output = json.dumps({"dependencies": [package]})
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a, code, output))


def test_patched_optional_release_passes(monkeypatch, capsys):
    report(monkeypatch, [], version="13.1.0", code=0)
    audit_dependencies.audit("requirements-optional.txt")
    assert "::warning::" not in capsys.readouterr().out


@pytest.mark.parametrize("lock", ["requirements.txt", "requirements-dev.txt", "requirements-optional.txt"])
def test_unpatched_pillow_blocks_every_lock(monkeypatch, capsys, lock):
    report(monkeypatch, [ADVISORY])
    with pytest.raises(SystemExit, match="Dependency audit failed"):
        audit_dependencies.audit(lock)
    assert ADVISORY["id"] in capsys.readouterr().out


@pytest.mark.parametrize("vulns,code", [
    ([dict(ADVISORY, fix_versions=["13.1.0"])], 1),
    ([ADVISORY, {"id": "another", "fix_versions": []}], 1),
    ([ADVISORY], 0),  # A reported finding takes precedence over a successful exit.
    ([], 1),  # Scanner exited unsuccessfully without a finding.
])
def test_inconsistent_or_failed_audits_block(monkeypatch, vulns, code):
    report(monkeypatch, vulns, code=code)
    with pytest.raises(SystemExit, match="Dependency audit failed"):
        audit_dependencies.audit("requirements-optional.txt")


def test_empty_audit_blocks(monkeypatch):
    empty = subprocess.CompletedProcess([], 0, '{"dependencies": []}')
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: empty)
    with pytest.raises(SystemExit, match="No packages audited"):
        audit_dependencies.audit("requirements-optional.txt")
