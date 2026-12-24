"""Only one unpatched optional finding can warn before the UTC deadline."""
import json
import subprocess
from datetime import date

import pytest

from scripts import audit_dependencies

BEFORE = date(2027, 1, 1)
ADVISORY = {"id": "CVE-2026-137940", "fix_versions": []}


def report(monkeypatch, vulns, *, version="13.0.0", code=1):
    package = {"name": "pillow", "version": version, "vulns": vulns}
    output = json.dumps({"dependencies": [package]})
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a, code, output))


def test_optional_warning_and_patched_release(monkeypatch, capsys):
    report(monkeypatch, [ADVISORY])
    audit_dependencies.audit("requirements-optional.txt", BEFORE)
    warning = capsys.readouterr().out
    assert "::warning::" in warning and ADVISORY["id"] in warning

    report(monkeypatch, [], version="13.1.0", code=0)
    audit_dependencies.audit("requirements-optional.txt", date(2027, 1, 2))
    assert "::warning::" not in capsys.readouterr().out


@pytest.mark.parametrize("lock,day", [
    ("requirements.txt", BEFORE),
    ("requirements-dev.txt", BEFORE),
    ("requirements-optional.txt", date(2027, 1, 2)),
])
def test_runtime_development_and_expiry_block(monkeypatch, lock, day):
    report(monkeypatch, [ADVISORY])
    with pytest.raises(SystemExit, match="Dependency audit failed"):
        audit_dependencies.audit(lock, day)


@pytest.mark.parametrize("vulns,version", [
    ([ADVISORY], "12.3.0"),
    ([dict(ADVISORY, fix_versions=["13.1.0"])], "13.0.0"),
    ([ADVISORY, {"id": "another", "fix_versions": []}], "13.0.0"),
    ([], "13.0.0"),  # Scanner exited unsuccessfully without a finding.
])
def test_no_other_failure_is_downgraded(monkeypatch, vulns, version):
    report(monkeypatch, vulns, version=version)
    with pytest.raises(SystemExit, match="Dependency audit failed"):
        audit_dependencies.audit("requirements-optional.txt", BEFORE)
