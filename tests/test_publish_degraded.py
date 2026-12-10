"""The nightly's failure step publishes a stale banner over the last published
data. It used to publish only when auto_update.py had stamped
pipeline_degraded itself, so a red test gate after a good predict step (or a
crash before the stamp) exited quietly: the site kept serving day-old numbers
with no banner while the pipeline issue sat open."""
import json
import os
import subprocess
import sys

import pytest

from pipeline import publish_degraded as pd_mod

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TONIGHT = "2026-10-04 01:40:00"


def test_this_runs_own_stamp_is_kept():
    website = {"is_stale": True, "pipeline_degraded": True,
               "degraded_reason": "data-health CRITICAL", "degraded_at": "2026-10-04 01:30:00"}
    assert pd_mod.failure_flags(website, {}, "test + lint gate", TONIGHT) == website


def test_an_unstamped_failure_still_gets_a_banner():
    flags = pd_mod.failure_flags({"is_stale": False}, {}, "test + lint gate", TONIGHT)
    assert flags["is_stale"] is True and flags["pipeline_degraded"] is True
    assert "test + lint gate" in flags["degraded_reason"]
    assert flags["degraded_at"] == TONIGHT


def test_last_nights_stamp_is_not_reported_as_tonights():
    """A run that dies before auto_update stamps leaves the published file,
    with last night's reason, in the working tree."""
    old = {"pipeline_degraded": True, "degraded_reason": "old", "degraded_at": "2026-10-03 01:30:00"}
    flags = pd_mod.failure_flags(old, old, "prediction step", TONIGHT)
    assert "prediction step" in flags["degraded_reason"] and flags["degraded_at"] == TONIGHT


def _published_repo(tmp_path, payload=None):
    """A repo whose last commit is the published data."""
    repo = tmp_path / "repo"
    (repo / "output").mkdir(parents=True)
    (repo / "docs").mkdir()
    wd = repo / "output" / "website_data.json"
    wd.write_text(json.dumps(payload or {"tournaments": ["published"], "is_stale": False}))
    (repo / "docs" / "keep.txt").write_text("x")
    for args in (["init", "-q"], ["add", "."], ["commit", "-q", "-m", "published"]):
        subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                       check=True, capture_output=True)
    return repo, wd


def test_publish_restores_last_published_data_and_applies_the_flags(tmp_path):
    repo, wd = _published_repo(tmp_path)
    # The failed run left fresh, untested output behind.
    wd.write_text(json.dumps({"tournaments": ["untested"], "is_stale": False}))
    pd_mod.publish(str(repo), "test + lint gate", TONIGHT)

    data = json.loads(wd.read_text())
    assert data["tournaments"] == ["published"]
    assert data["pipeline_degraded"] is True and data["is_stale"] is True
    assert "test + lint gate" in data["degraded_reason"]


def test_a_half_written_payload_still_publishes_the_banner(tmp_path):
    """The old step exited when the file would not parse, which is exactly
    when a crash mid-write leaves it."""
    repo, wd = _published_repo(tmp_path)
    wd.write_text('{"tournaments": [')
    pd_mod.publish(str(repo), "prediction step", TONIGHT)

    data = json.loads(wd.read_text())
    assert data["tournaments"] == ["published"]
    assert data["pipeline_degraded"] is True


def test_a_failed_restore_stamps_nothing(tmp_path):
    repo, wd = _published_repo(tmp_path)
    wd.write_text(json.dumps({"tournaments": ["untested"]}))
    with pytest.raises(RuntimeError, match="could not restore"):
        pd_mod.publish(str(repo), "test + lint gate", TONIGHT, ref="no-such-ref")
    assert json.loads(wd.read_text()) == {"tournaments": ["untested"]}


def test_a_published_file_without_tournaments_is_not_stamped(tmp_path):
    repo, wd = _published_repo(tmp_path, payload={"is_stale": False})
    with pytest.raises(RuntimeError, match="no tournaments"):
        pd_mod.publish(str(repo), "test + lint gate", TONIGHT)


def test_the_workflow_restores_from_the_remote_and_names_the_failed_step():
    path = os.path.join(PROJECT_ROOT, ".github", "workflows", "daily_update.yml")
    with open(path) as fh:
        yml = fh.read()
    banner = yml.split("Publish degraded-state banner on failure")[1].split("Pipeline summary")[0]
    assert 'python3 -m pipeline.publish_degraded "$FAILED_STEP" "$published_ref" "$recovery"' in banner
    assert banner.index("git fetch") < banner.index("pipeline.publish_degraded")
    assert "steps.gate.outcome == 'failure'" in banner
    assert 'if not degraded.get("pipeline_degraded")' not in banner


def test_failure_restores_the_tracked_pending_candidate_before_rebase(tmp_path):
    repo, _ = _published_repo(tmp_path)
    candidate = repo / 'output/forecast_candidate.json'
    candidate.write_text('{"published_baseline":true}')
    for args in [['add', 'output/forecast_candidate.json'], ['commit', '-q', '-m', 'candidate baseline']]:
        subprocess.run(['git', '-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@t', *args],
                       check=True, capture_output=True)
    candidate.write_text('{"untested_candidate":true}')
    pd_mod.publish(str(repo), 'test + lint gate', TONIGHT)
    assert json.loads(candidate.read_text()) == {'published_baseline': True}


def test_isolated_recovery_preserves_a_conflicted_checkout_and_publishes_to_the_remote(tmp_path, monkeypatch):
    repo, wd = _published_repo(tmp_path)

    def git(*args, cwd=repo, check=True):
        return subprocess.run(['git', '-C', str(cwd), '-c', 'user.name=t', '-c', 'user.email=t@t',
                               *args], check=check, capture_output=True, text=True)

    branch = git('branch', '--show-current').stdout.strip()
    remote = tmp_path / 'remote.git'
    git('clone', '--bare', str(repo), str(remote))
    git('remote', 'add', 'origin', str(remote))
    # A local nightly commit races with a different committed remote payload.
    git('switch', '-c', 'remote-change')
    wd.write_text(json.dumps({'tournaments': ['new remote'], 'is_stale': False}))
    git('add', '.')
    git('commit', '-qm', 'remote data')
    git('push', 'origin', f'HEAD:{branch}')
    git('switch', branch)
    wd.write_text(json.dumps({'tournaments': ['unpublished nightly'], 'is_stale': False}))
    git('add', '.')
    git('commit', '-qm', 'nightly data')
    git('fetch', 'origin', branch)
    assert git('rebase', 'FETCH_HEAD', check=False).returncode != 0
    original_status = git('status', '--porcelain').stdout
    original_bytes = wd.read_bytes()
    assert 'UU output/website_data.json' in original_status

    recovery = tmp_path / 'recovery'
    published_ref = git('rev-parse', 'FETCH_HEAD').stdout.strip()
    git('worktree', 'add', '--detach', str(recovery), published_ref)
    subprocess.run([sys.executable, '-m', 'pipeline.publish_degraded', 'commit step',
                    published_ref, str(recovery)], cwd=repo,
                   env={**os.environ, 'PYTHONPATH': PROJECT_ROOT}, check=True, capture_output=True)
    data = json.loads((recovery / 'output/website_data.json').read_text())
    assert data['tournaments'] == ['new remote']
    assert data['is_stale'] and data['pipeline_degraded']
    assert 'commit step' in data['degraded_reason']
    # Regenerate the browser/Ask assets, then exercise the publication entry
    # point with a synthetic build response and exactly those served bytes.
    from io import BytesIO
    from pipeline import config, deploy_hook, site_html
    from verify_checksums import generate_manifest

    data_dir = recovery / 'docs/data'
    data_dir.mkdir()
    (data_dir / 'tournaments.js').write_text('const TOURNAMENT_DATA = {};')
    (data_dir / 'performance_data.js').write_text('const PERFORMANCE_DATA = {};')
    monkeypatch.setattr(config, 'SITE_DIR', str(recovery / 'docs'))
    monkeypatch.setattr(config, 'OUTPUT_DIR', str(recovery / 'output'))
    monkeypatch.setattr(config, 'WEBSITE_JSON', str(recovery / 'output/website_data.json'))
    site_html.step_update_html()
    expected = (data_dir / 'website_data.json').read_bytes()
    assert json.loads(expected) == data
    assert expected.decode() in (data_dir / 'tournaments.js').read_text()
    candidate = recovery / 'output/forecast_candidate.json'
    candidate.write_text(json.dumps({'asset_sha256': 'previous-unstamped-asset'}))
    ledger = recovery / 'output/forecast_ledger.csv'
    ledger.write_text('existing published ledger\n')
    generate_manifest(str(recovery / 'output'))
    checksums = recovery / 'output/checksums.json'
    prior_checksums = checksums.read_bytes()

    class Opener:
        def open(self, request, timeout):
            if request.get_method() == 'POST':
                raw = json.dumps({'success': True, 'result': {
                    'build_uuid': '00000000-0000-4000-8000-000000000001'}}).encode()
            else:
                assert request.full_url == deploy_hook.ASSET_URL
                raw = expected
            response = BytesIO(raw)
            response.status = 200
            return response

    monkeypatch.chdir(recovery)
    monkeypatch.setenv('CLOUDFLARE_DEPLOY_HOOK',
                       'https://api.cloudflare.com/client/v4/workers/builds/deploy_hooks/synthetic_test_hook')
    monkeypatch.setattr(deploy_hook.urllib.request, 'build_opener', lambda *_: Opener())
    assert deploy_hook.main() == 0
    assert ledger.read_text() == 'existing published ledger\n'
    assert checksums.read_bytes() == prior_checksums
    assert not (recovery / 'output/forecast_publications.json').exists()
    git('add', 'output', 'docs', cwd=recovery)
    git('commit', '-qm', 'degraded recovery', cwd=recovery)
    git('pull', '--rebase', 'origin', branch, cwd=recovery)
    git('push', 'origin', f'HEAD:{branch}', cwd=recovery)
    published = json.loads(git('show', f'{branch}:output/website_data.json', cwd=remote).stdout)
    assert published == data
    assert git('status', '--porcelain').stdout == original_status
    assert wd.read_bytes() == original_bytes


def test_publication_and_provenance_use_the_successful_recovery_worktree():
    import yaml
    with open(os.path.join(PROJECT_ROOT, '.github/workflows/daily_update.yml')) as fh:
        steps = yaml.safe_load(fh)['jobs']['scrape-and-update']['steps']
    degraded = next(s for s in steps if s.get('id') == 'degraded')
    assert 'git worktree add --detach "$recovery" "$published_ref"' in degraded['run']
    assert 'echo "worktree=$recovery" >> "$GITHUB_OUTPUT"' in degraded['run']
    for name in ['Request build and verify published data', 'Commit confirmed publication provenance']:
        step = next(s for s in steps if s.get('name') == name)
        assert step['working-directory'] == '${{ steps.degraded.outputs.worktree || github.workspace }}'
