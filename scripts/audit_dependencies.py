"""Audit each lock separately so optional tools cannot relax the nightly gate."""
import json
import subprocess

LOCKS = ("requirements.txt", "requirements-dev.txt", "requirements-optional.txt")


def audit(lock):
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

    for package, version, advisory, fixes in findings:
        print(f"{package} {version} {advisory} (fix versions: {', '.join(fixes) or 'none listed'})")
    raise SystemExit(f"Dependency audit failed for {lock}")


if __name__ == "__main__":
    for lock in LOCKS:
        audit(lock)
