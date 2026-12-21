import copy
import json
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError

import pytest

from scripts import check_release_health as monitor

NOW = datetime(2026, 12, 13, 6, tzinfo=timezone.utc)


def inputs():
    website = {'generated': '2026-12-13', 'counts_through': '2026-12-12', 'is_stale': False}
    runs = {'workflow_runs': [{'id': day, 'created_at': f'2026-12-{day}T01:30:00Z',
                              'event': 'schedule', 'status': 'completed', 'conclusion': 'success',
                              'jobs': [{'steps': [{'name': name, 'conclusion': 'success'} for name in monitor.HEALTHY_STEPS]}]}
                             for day in [11, 12, 13]]}
    current = {'n_events': 2, 'pooled': {'1': {'n': 2, 'coverage': 100, 'coverage_ci': [34.2, 100]}}}
    performance = {'live_record': {'evaluation_periods': [
        {'state': 'archived', 'results': {'pooled': {'1': {'n': 100, 'coverage': 0}}}},
        {'state': 'active', 'results': current}]}}
    return website, {'ok': True}, runs, performance


def test_fresh_publication_and_small_current_sample_do_not_claim_calibration():
    failures, lines = monitor.assess(*inputs(), NOW)
    assert failures == []
    assert any('conclusion remains pending' in line for line in lines)
    assert sum('scheduled nightly succeeded' in line for line in lines) == 3


@pytest.mark.parametrize('fault', ['missing', 'failed', 'pending', 'manual'])
def test_missing_or_unsuccessful_schedules_fail_even_with_manual_recovery(fault):
    data = inputs()
    run = data[2]['workflow_runs'][-1]
    if fault == 'missing': data[2]['workflow_runs'].pop()
    if fault == 'failed': run['conclusion'] = 'failure'
    if fault == 'pending': run['status'] = 'in_progress'
    if fault == 'manual': run['event'] = 'workflow_dispatch'
    assert monitor.assess(*data, NOW)[0]


@pytest.mark.parametrize('field,value', [('is_stale', True), ('pipeline_degraded', True),
                                      ('generated', '2026-12-11'), ('generated', '2026-12-14'),
                                      ('counts_through', '2026-12-11')])
def test_stale_or_future_publication_fails(field, value):
    data = inputs()
    data[0][field] = value
    assert monitor.assess(*data, NOW)[0]


def test_mature_current_undercoverage_fails_but_uncertainty_does_not():
    data = inputs()
    metric = data[3]['live_record']['evaluation_periods'][1]['results']['pooled']['1']
    metric.update(n=30, coverage=50, coverage_ci=[33, 67])
    assert any('below the 80%' in f for f in monitor.assess(*data, NOW)[0])
    metric['coverage_ci'] = [30, 85]
    assert monitor.assess(*data, NOW)[0] == []
    broken = copy.deepcopy(data)
    broken[3]['live_record']['evaluation_periods'][1]['results']['pooled']['1']['coverage'] = float('nan')
    with pytest.raises(ValueError, match='invalid_calibration'):
        monitor.assess(*broken, NOW)


def test_api_failure_is_a_failed_check(monkeypatch, capsys):
    def fail(*args, **kwargs): raise OSError('synthetic private diagnostic')
    monkeypatch.setattr(monitor, 'read_url', fail)
    assert monitor.main() == 1
    assert 'synthetic private' not in capsys.readouterr().out


def test_token_cannot_be_sent_to_another_destination():
    with pytest.raises(ValueError, match='unexpected_authenticated_destination'):
        monitor.read_url('https://foreign.example', token='synthetic')


@pytest.mark.parametrize('mismatch', [None, 'website', 'performance', 'cards', 'embedded', 'health_null', 'health_list'])
def test_main_checks_actual_publication_bytes_and_writes_summary(tmp_path, monkeypatch, capsys, mismatch):
    website, health, runs, performance = inputs()
    if mismatch == 'health_null': health = None
    if mismatch == 'health_list': health = []
    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None): return NOW
    monkeypatch.setattr(monitor, 'datetime', FrozenDateTime)
    monkeypatch.setattr(monitor, 'ROOT', tmp_path)
    (tmp_path / 'docs/data').mkdir(parents=True)
    (tmp_path / 'output').mkdir()
    website_raw = json.dumps(website).encode()
    (tmp_path / 'docs/data/website_data.json').write_bytes(website_raw)
    cards = b'const TOURNAMENT_DATA = ' + (b'{}' if mismatch == 'embedded' else website_raw) + b';'
    (tmp_path / 'docs/data/tournaments.js').write_bytes(cards)
    (tmp_path / 'docs/data/performance_data.js').write_bytes(b'publication')
    (tmp_path / 'output/performance_data.json').write_text(json.dumps(performance))
    summary = tmp_path / 'summary.md'
    monkeypatch.setenv('GITHUB_STEP_SUMMARY', str(summary))
    monkeypatch.setenv('GH_TOKEN', 'synthetic')
    def fetch(url, *, token=None):
        assert token == ('synthetic' if url.startswith('https://api.github.com/') else None)
        for run in runs['workflow_runs']:
            if url == monitor.JOBS.format(run_id=run['id']):
                return json.dumps({'total_count': 1, 'jobs': run['jobs']}).encode()
        return {monitor.SITE + '/data/website_data.json': website_raw + (b' ' if mismatch == 'website' else b''),
                monitor.SITE + '/data/tournaments.js': b'changed' if mismatch == 'cards' else cards,
                monitor.SITE + '/data/performance_data.js': b'changed' if mismatch == 'performance' else b'publication',
                monitor.SITE + '/health': json.dumps(health).encode(),
                monitor.RUNS: json.dumps(runs).encode()}[url]
    monkeypatch.setattr(monitor, 'read_url', fetch)
    assert monitor.main() == (0 if mismatch is None else 1)
    assert summary.read_text() == capsys.readouterr().out.rstrip() + '\n'


@pytest.mark.parametrize('status,size,valid', [(200, 8_000_000, True), (200, 8_000_001, False), (503, 1, False)])
def test_network_reader_enforces_timeout_size_and_status(monkeypatch, status, size, valid):
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self, limit):
            assert limit == 8_000_001
            return b'x' * size
    Response.status = status
    class Opener:
        def open(self, request, timeout):
            assert request.full_url == monitor.RUNS and timeout == 30
            assert request.get_header('Authorization') == 'Bearer synthetic'
            return Response()
    def opener(handler):
        assert isinstance(handler, monitor.NoRedirect)
        return Opener()
    monkeypatch.setattr(monitor, 'build_opener', opener)
    if valid:
        assert len(monitor.read_url(monitor.RUNS, token='synthetic')) == size
    else:
        with pytest.raises(ValueError, match='invalid_response'):
            monitor.read_url(monitor.RUNS, token='synthetic')


def test_malformed_health_shape_fails():
    data = inputs()
    with pytest.raises(ValueError, match='invalid_health_payload'):
        monitor.assess(data[0], [], data[2], data[3], NOW)


def test_authenticated_redirect_is_rejected_without_forwarding_token(monkeypatch):
    requests = []
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append((self.path, self.headers.get('Authorization')))
            self.send_response(302)
            self.send_header('Location', '/sink')
            self.end_headers()
        def log_message(self, *args): pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    endpoint = f'http://127.0.0.1:{server.server_port}/runs'
    monkeypatch.setattr(monitor, 'RUNS', endpoint)
    try:
        with pytest.raises(HTTPError):
            monitor.read_url(endpoint, token='synthetic')
        assert requests == [('/runs', 'Bearer synthetic')]
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_before_daily_deadline_checks_previous_completed_nights():
    data = inputs()
    early = datetime(2026, 12, 14, 0, 30, tzinfo=timezone.utc)
    assert monitor.assess(*data, early)[0] == []


@pytest.mark.parametrize('outcome', ['failure', 'skipped'])
def test_successful_but_degraded_nightly_fails(outcome):
    data = inputs()
    # A previous degraded night must not be hidden by today's healthy data.
    steps = data[2]['workflow_runs'][0]['jobs'][0]['steps']
    next(step for step in steps if step['name'] == 'Run scraper')['conclusion'] = outcome
    assert any('degraded or incomplete' in f for f in monitor.assess(*data, NOW)[0])
