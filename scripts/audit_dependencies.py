"""Audit each lock separately so optional tools cannot relax the nightly gate."""
import json
import subprocess
from datetime import date, datetime, timezone

OPTIONAL = "requirements-optional.txt"
LOCKS = ("requirements.txt", "requirements-dev.txt", OPTIONAL)


def audit(lock, today):
    print(f"Auditing {lock}", flush=True)
    result = subprocess.run(
        ["pip-audit", "--disable-pip", "--strict", "-r", lock,
         "--format", "json", "--desc", "off", "--aliases", "off"],
        stdout=subprocess.PIPE, text=True,
    )
    if result.returncode not in (0, 1) or not result.stdout.strip():
        raise SystemExit(f"pip-audit failed for {lock} (exit {result.returncode})")
    packages = json.loads(result.stdout)["dependencies"]
    if not packages:
        raise SystemExit(f"No packages audited in {lock}")
    findings = [(p["name"], p["version"], v["id"], v["fix_versions"])
                for p in packages for v in p["vulns"]]
    if not findings and result.returncode == 0:
        return

    # Local chart, PDF and icon tools do not use ImageMath. Remove on the
    # Pillow update: https://github.com/python-pillow/Pillow/issues/10276
    if (lock == OPTIONAL and today < date(2027, 1, 2) and result.returncode == 1
            and findings == [("pillow", "13.0.0", "CVE-2026-137940", [])]):
        print("::warning::Optional Pillow 13.0.0 has CVE-2026-137940. "
              "Update the lock by 2027-01-02 UTC.")
        return

    for package, version, advisory, fixes in findings:
        print(f"{package} {version} {advisory} (fix versions: {', '.join(fixes) or 'none listed'})")
    raise SystemExit(f"Dependency audit failed for {lock}")


if __name__ == "__main__":
    for lock in LOCKS:
        audit(lock, datetime.now(timezone.utc).date())
