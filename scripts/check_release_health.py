"""Read-only daily publication and prospective calibration checks."""
import json
import math
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import Request, build_opener

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline.deploy_hook import NoRedirect

ROOT = Path(__file__).resolve().parents[1]
SITE = 'https://chessentries.com'
RUNS = 'https://api.github.com/repos/HaterAndrew/chess-prediction/actions/workflows/daily_update.yml/runs?event=schedule&per_page=10'
JOBS = 'https://api.github.com/repos/HaterAndrew/chess-prediction/actions/runs/{run_id}/jobs?per_page=100'
HEALTHY_STEPS = {'Run scraper', 'Update predictions', 'Test + lint gate',
                 'Commit and push changes', 'Request build and verify published data',
                 'Commit confirmed publication provenance'}


def read_url(url, *, token=None):
    headers = {'User-Agent': 'Chessentries health monitor', 'Cache-Control': 'no-cache'}
    if token:
        if url != RUNS and not re.fullmatch(re.escape(JOBS).replace(r'\{run_id\}', r'[1-9][0-9]*'), url):
            raise ValueError('unexpected_authenticated_destination')
        headers['Authorization'] = f'Bearer {token}'
    with build_opener(NoRedirect()).open(Request(url, headers=headers), timeout=30) as response:
        raw = response.read(8_000_001)
        if response.status != 200 or len(raw) > 8_000_000:
            raise ValueError('invalid_response')
        return raw


def assess(website, health, runs, performance, now):
    if not all(isinstance(value, dict) for value in (website, health, runs, performance)):
        raise ValueError('invalid_health_payload')
    failures, lines = [], []
    if health.get('ok') is not True:
        failures.append('Public Worker health failed.')
    if website.get('is_stale') is not False or website.get('pipeline_degraded'):
        failures.append('Public data is stale or degraded.')
    generated = datetime.fromisoformat(website['generated'])
    generated = generated.replace(tzinfo=timezone.utc) if generated.tzinfo is None else generated.astimezone(timezone.utc)
    if not timedelta(0) <= now - generated <= timedelta(hours=36):
        failures.append('Public data generation time is outside the freshness window.')
    # The 01:15 nightly is due by the existing 05:45 UTC health schedule.
    # Manual probes before that deadline assess the preceding three nights.
    due_day = (now - timedelta(hours=5, minutes=45)).date()
    counts = website.get('counts_through', '')
    if not (due_day - timedelta(days=1)).isoformat() <= counts <= (now.date() - timedelta(days=1)).isoformat():
        failures.append('Registration counts do not cover the latest due nightly.')

    by_day = {}
    for run in sorted(runs['workflow_runs'], key=lambda r: r['created_at']):
        if run.get('event') == 'schedule':
            by_day[run['created_at'][:10]] = run
    for offset in range(3):
        day = (due_day - timedelta(days=offset)).isoformat()
        run = by_day.get(day)
        if run is None:
            failures.append(f'No scheduled nightly run for {day}.')
        elif run.get('status') != 'completed' or run.get('conclusion') != 'success':
            failures.append(f'Scheduled nightly run did not succeed for {day}.')
        else:
            steps = {step['name']: step.get('conclusion') for job in run['jobs'] for step in job['steps']}
            if any(steps.get(name) != 'success' for name in HEALTHY_STEPS):
                failures.append(f'Scheduled nightly was degraded or incomplete for {day}.')
            else:
                lines.append(f'- {day}: scheduled nightly succeeded (run {int(run["id"])}).')

    periods = performance['live_record']['evaluation_periods']
    current = [p['results'] for p in periods if p['state'] == 'active']
    if len(current) != 1:
        raise ValueError('invalid_current_evaluation')
    lines.append(f'- Current evaluation: {int(current[0]["n_events"])} completed events.')
    pooled = current[0]['pooled']
    if not pooled:
        lines.append('- Calibration awaits completed events; no conclusion yet.')
    for horizon, metric in sorted(pooled.items(), key=lambda item: int(item[0]), reverse=True):
        n, coverage = metric['n'], metric['coverage']
        lower, upper = metric['coverage_ci']
        if (not isinstance(n, int) or isinstance(n, bool) or n < 1
                or not all(isinstance(v, (int, float)) and math.isfinite(v)
                           and 0 <= v <= 100 for v in [coverage, lower, upper])
                or not lower <= coverage <= upper):
            raise ValueError('invalid_calibration_metric')
        lines.append(f'- T-{int(horizon)}: coverage {coverage}% (95% interval {lower}-{upper}%), n={n}.')
        if n < 20:
            lines.append('  Sample below 20; calibration conclusion remains pending.')
        elif upper < 80:
            failures.append(f'Current T-{int(horizon)} interval coverage is below the 80% target (95% upper bound {upper}%).')
    return failures, lines


def main():
    now = datetime.now(timezone.utc)
    try:
        raw = read_url(SITE + '/data/website_data.json')
        if raw != (ROOT / 'docs/data/website_data.json').read_bytes():
            raise ValueError('published_website_mismatch')
        cards = read_url(SITE + '/data/tournaments.js')
        if cards != (ROOT / 'docs/data/tournaments.js').read_bytes():
            raise ValueError('published_tournaments_mismatch')
        embedded = cards.partition(b'const TOURNAMENT_DATA = ')[2]
        if not embedded.startswith(raw.strip() + b';'):
            raise ValueError('embedded_tournaments_mismatch')
        if read_url(SITE + '/data/performance_data.js') != (ROOT / 'docs/data/performance_data.js').read_bytes():
            raise ValueError('published_performance_mismatch')
        token = os.environ.get('GH_TOKEN')
        runs = json.loads(read_url(RUNS, token=token))
        due_day = (now - timedelta(hours=5, minutes=45)).date()
        days = {(due_day - timedelta(days=i)).isoformat() for i in range(3)}
        for run in runs['workflow_runs']:
            if run['created_at'][:10] in days and run.get('event') == 'schedule':
                jobs = json.loads(read_url(JOBS.format(run_id=int(run['id'])), token=token))
                if jobs['total_count'] != len(jobs['jobs']):
                    raise ValueError('incomplete_job_evidence')
                run['jobs'] = jobs['jobs']
        failures, lines = assess(json.loads(raw), json.loads(read_url(SITE + '/health')), runs,
                                 json.loads((ROOT / 'output/performance_data.json').read_bytes()), now)
    except (OSError, ValueError, TypeError, KeyError, IndexError):
        failures, lines = ['Health verification could not complete; inspect publication, API availability and payload contracts.'], []
    report = '\n'.join(['## Daily Release Health', *lines, *[f'- FAIL: {f}' for f in failures]]) + '\n'
    print(report)
    if summary := os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(summary, 'a') as output:
            output.write(report)
    return 1 if failures else 0


if __name__ == '__main__':
    raise SystemExit(main())
