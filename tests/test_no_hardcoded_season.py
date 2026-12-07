"""Guard: the current season must come from shared.season, not a literal.

2026-09-07 review. The season was a bare `2026` in at least ten production
modules — training cutoffs, the rolling-retrain set, the recal cohort,
EVAL_YEARS, the in-progress exclusions. Nothing crashes on 2027-01-01; the
model just stops folding newly completed events into training, the CI
calibration window keeps aging, and the performance page stops adding folds.
Silent staleness with a known date.

This test fails on a new bare current-year literal in the scanned modules, so
the next January is a test failure rather than a quiet accuracy decay.

Comments and strings are ignored. Fixed historical cutoffs can be allowed
on a single source line with a documented reason.
"""
import ast
import os
import pathlib
import sys

import pytest

PROJECT_DIR = pathlib.Path(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, str(PROJECT_DIR))

from shared.season import CURRENT_SEASON  # noqa: E402

# The production surfaces that decide what the model trains on and grades.
SCANNED = [
    "model/fitting.py",
    "model/constants.py",
    "model/core.py",
    "model/nowcast.py",
    "model/recalibration.py",
    "model/walkins.py",
    "model/data_io.py",
    "perf/folds.py",
    "perf/evaluation.py",
    "perf/report.py",
    "sitebuild/main.py",
    "pipeline/run_log.py",
    "pipeline/steps.py",
    "recalibrate.py",
    "ratio_model.py",
    "06_walk_in_multipliers.py",
    # 2026-09-17: the literals that kept next season's open events off the site.
    "scrapers/entries.py",
    "scrapers/metadata_sync.py",
    "sitebuild/cards.py",
    "sitebuild/metadata.py",
    "sitebuild/history.py",
    "sitebuild/scrape_join.py",
    "sitebuild/editions.py",
    "model/curves.py",
    "healthcheck/context.py",
    "healthcheck/checks.py",
    "merge_fees.py",
    "fees/discover.py",
    "update_metadata.py",
    "validate_fees.py",
    "tools/verify_dates.py",
]

# path -> exact source lines allowed to use a fixed historical cutoff.
ALLOWED_LINES = {
    # 2027 was the first season for the separate events that inherit section history.
    "sitebuild/metadata.py": {"if myear >= 2027:"},
}


def _season_literals(path):
    """Return line numbers where CURRENT_SEASON appears as a bare int literal.

    Parses rather than greps: a year inside a comment, a docstring, or a string
    is documentation, not a decision the pipeline makes. Only real integer
    constants in code count.
    """
    src = (PROJECT_DIR / path).read_text()
    lines = src.splitlines()
    tree = ast.parse(src, filename=str(path))
    allowed = ALLOWED_LINES.get(path, set())
    return sorted({node.lineno for node in ast.walk(tree)
                   if isinstance(node, ast.Constant) and type(node.value) is int
                   and node.value == CURRENT_SEASON
                   and lines[node.lineno - 1].strip() not in allowed})


@pytest.mark.parametrize("path", SCANNED)
def test_no_bare_current_season_literal(path):
    full = PROJECT_DIR / path
    if not full.exists():
        pytest.skip(f"{path} does not exist")
    hits = _season_literals(path)
    assert hits == [], (
        f"{path} hardcodes the current season ({CURRENT_SEASON}) at line(s) "
        f"{hits}. Import CURRENT_SEASON from shared.season instead, or add an "
        f"line to ALLOWED_LINES with the reason the year is genuinely fixed.")


def test_guard_reports_dynamic_season_literal_alongside_fixed_cutoff(tmp_path, monkeypatch):
    monkeypatch.setitem(globals(), 'PROJECT_DIR', tmp_path)
    monkeypatch.setitem(globals(), 'CURRENT_SEASON', 2027)
    path = "sitebuild/metadata.py"
    sample = tmp_path / path
    sample.parent.mkdir()
    sample.write_text(
        '# A 2027 comment\n'
        'DOC = "2027 rules"\n'
        'if myear >= 2027:\n'
        '    pass\n'
        'ACTIVE_SEASON = 2027\n'
    )
    assert _season_literals(path) == [5]


def test_eval_years_tracks_the_season():
    """perf.folds must not pin its fold list to a fixed final year."""
    from shared.season import eval_years
    years = eval_years()
    assert years[-1] == CURRENT_SEASON
    assert years[0] == 2022
    assert years == sorted(years)
