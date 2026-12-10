"""The site builder joins scrape rows to cards on the edition, not the family.

2026-09-17. With the 2027 Atlantic City Open taking entries while the 2026
edition sits finished in the same files, a family-only join hands one edition
the other's numbers: the 2027 card would inherit the 2026 final count of 424,
or the finished 2026 card would be overwritten with the single 2027 entry.
"""
import pandas as pd
import pytest

from sitebuild import scrape_join as sj


def _scrape(rows):
    df = pd.DataFrame(rows, columns=["date", "tournament_name", "entry_count",
                                     "active_count", "withdrawal_count"])
    df["date"] = pd.to_datetime(df["date"])
    return sj.annotate_editions(df, default_year=2026)


@pytest.fixture
def scrape():
    return _scrape([
        ("2026-03-20", "2026 Atlantic City Open", 400, 390, 10),
        ("2026-03-24", "2026 Atlantic City Open", 424, 401, 23),
        ("2026-09-15", "2027 Atlantic City Open", 0, 0, 0),
        ("2026-09-16", "2027 Atlantic City Open", 1, 1, 0),
        ("2026-09-17", "2027 Atlantic City Open", 3, 2, 1),
        ("2026-09-17", "2027 Golden State Open", 0, 0, 0),
    ])


def test_annotate_splits_name_into_family_and_year(scrape):
    got = set(zip(scrape["family"], scrape["year"]))
    assert got == {("Atlantic City Open", 2026), ("Atlantic City Open", 2027),
                   ("Golden State Open", 2027)}


def test_annotate_gives_unlabelled_names_the_default_year():
    df = _scrape([("2026-09-17", "Boston Chess Congress", 5, 5, 0)])
    assert list(df["year"]) == [2026]
    assert list(df["family"]) == ["Boston Chess Congress"]


def test_latest_by_edition_keeps_both_editions_of_a_family(scrape):
    latest = sj.latest_by_edition(scrape)
    by = {(r["family"], r["year"]): r for _, r in latest.iterrows()}
    assert by[("Atlantic City Open", 2026)]["entry_count"] == 424
    assert by[("Atlantic City Open", 2027)]["entry_count"] == 3
    assert len(latest) == 3


def test_counts_lookup_is_keyed_on_the_edition(scrape):
    lookup = sj.counts_by_edition(sj.latest_by_edition(scrape))
    assert lookup[("Atlantic City Open", 2027)] == {"net": 2, "gross": 3, "wd": 1}
    assert lookup[("Atlantic City Open", 2026)] == {"net": 401, "gross": 424, "wd": 23}
    assert lookup[("Golden State Open", 2027)] == {"net": 0, "gross": 0, "wd": 0}


def test_daily_series_reads_one_edition_only(scrape):
    series, start = sj.scrape_daily_series(scrape, "Atlantic City Open", 2027, 3)
    assert series == [[0, 0], [1, 1], [2, 3]]
    assert start == "2026-09-15"
    series_26, start_26 = sj.scrape_daily_series(scrape, "Atlantic City Open", 2026, 424)
    assert series_26 == [[0, 400], [4, 424]]
    assert start_26 == "2026-03-20"


def test_daily_series_falls_back_to_a_single_point(scrape):
    series, start = sj.scrape_daily_series(scrape, "Golden State Open", 2027, 0)
    assert series == [[0, 0]]
    assert start is None


def test_withdrawals_do_not_change_the_chart_count_basis():
    scrape = _scrape([
        ("2026-12-08", "2027 Chicago Open", 3, 3, 0),
        ("2026-12-09", "2027 Chicago Open", 4, 2, 2),
        ("2026-12-09", "2027 Chicago Open", 5, 1, 4),
        ("2026-12-10", "2027 Chicago Open", 5, 0, 5),
    ])
    original = scrape.copy(deep=True)
    series, start = sj.scrape_daily_series(scrape, "Chicago Open", 2027, 5)
    assert series == [[0, 3], [1, 5], [2, 5]]
    assert start == "2026-12-08"
    assert sj.consecutive_zero_scrape_days(scrape, "Chicago Open", 2027, 3) == 0
    pd.testing.assert_frame_equal(scrape, original)


def test_zero_streak_counts_one_edition_only(scrape):
    # The 2026 edition's hundreds of entries must not mask a 2027 zero streak,
    # and the 2027 zeros must not leak into the 2026 edition.
    assert sj.consecutive_zero_scrape_days(scrape, "Golden State Open", 2027, 3) == 1
    assert sj.consecutive_zero_scrape_days(scrape, "Atlantic City Open", 2027, 3) == 0
    assert sj.consecutive_zero_scrape_days(scrape, "Atlantic City Open", 2026, 3) == 0


def test_zero_streak_of_a_never_scraped_edition_is_the_threshold(scrape):
    assert sj.consecutive_zero_scrape_days(scrape, "Liberty Bell Open", 2027, 3) == 3


def test_edition_mask_selects_the_matching_year_only():
    summary = pd.DataFrame({
        "family": ["Atlantic City Open", "Atlantic City Open", "World Open top 6 sections"],
        "tournament_year": [2026, 2027, 2027],
    })
    mask = sj.edition_mask(summary, "Atlantic City Open", 2027)
    assert list(mask) == [False, True, False]
    # comma/whitespace variants still fold through canonicalize_family
    mask_wo = sj.edition_mask(summary, "World Open, top 6 sections", 2027)
    assert list(mask_wo) == [False, False, True]


def test_chart_tail_extends_a_stale_archive_without_changing_the_model_corpus():
    from pipeline_utils import build_chart_series, chart_series_start_date

    daily = pd.DataFrame({'tid': [1, 1], 'T': [112, 105], 'cum_regs': [24, 25]})
    original = daily.copy(deep=True)
    summary = pd.DataFrame({'tid': [1], 'family': ['World Open top 6 sections'],
                            'tournament_year': [2026]})
    calendar = pd.DataFrame({'tid': [1], 'start': [pd.Timestamp('2026-07-01')],
                             'end': [pd.Timestamp('2026-07-05')]})
    scrape = _scrape([
        ('2026-03-18', '2026 World Open, top 6 sections', 30, 29, 1),  # overlapping day
        ('2026-06-30', '2026 World Open, top 6 sections', 968, 950, 18),
        ('2026-07-05', '2026 World Open, top 6 sections', 1066, 1040, 26),
        ('2026-07-06', '2026 World Open, top 6 sections', 1066, 1040, 26),  # after end
        ('2026-06-30', '2027 World Open, top 6 sections', 9999, 9999, 0),
        ('2026-06-30', '2026 World Open, lower sections', 9999, 9999, 0),
    ])
    chart = sj.extend_chart_daily(daily, scrape, summary, calendar)
    assert build_chart_series(1, chart, 1066) == [[0, 24], [7, 25], [111, 968], [116, 1066]]
    assert chart_series_start_date(1, chart, pd.Timestamp('2026-07-01')) == '2026-03-11'
    pd.testing.assert_frame_equal(daily, original)


def test_chart_tail_without_matching_observations_or_dates_keeps_the_archive():
    daily = pd.DataFrame({'tid': [1], 'T': [10], 'cum_regs': [25]})
    summary = pd.DataFrame({'tid': [1], 'family': ['Synthetic Open'], 'tournament_year': [2026]})
    calendar = pd.DataFrame({'tid': [1], 'start': [pd.NaT], 'end': [pd.NaT]})
    scrape = _scrape([('2026-06-30', '2026 Synthetic Open', 100, 90, 10)])
    pd.testing.assert_frame_equal(sj.extend_chart_daily(daily, scrape, summary, calendar), daily)
    calendar['start'] = pd.Timestamp('2026-07-01')
    summary['tournament_year'] = 2027
    pd.testing.assert_frame_equal(sj.extend_chart_daily(daily, scrape, summary, calendar), daily)


def test_completed_chart_dates_come_from_the_written_archive_not_model_fallbacks():
    from pipeline_utils import build_chart_series, chart_series_start_date

    # Model fallback placed these stale March observations in late June.
    daily = pd.DataFrame({'tid': [1, 1], 'T': [7, 0], 'cum_regs': [24, 25]})
    written = pd.DataFrame({'tid': [1, 1], 'T': [7, 0], 'cum_regs': [24, 25]})
    summary = pd.DataFrame({'tid': [1], 'family': ['World Open top 6 sections'],
                            'tournament_year': [2026], 'last_reg': ['2026-03-20 23:31:56']})
    calendar = pd.DataFrame({'tid': [1], 'start': [pd.Timestamp('2026-07-01')],
                             'end': [pd.Timestamp('2026-07-05')]})
    scrape = _scrape([('2026-06-30', '2026 World Open, top 6 sections', 968, 950, 18),
                      ('2026-07-05', '2026 World Open, top 6 sections', 1066, 1040, 26)])
    chart = sj.extend_chart_daily(daily, scrape, summary, calendar, written_daily=written)
    assert chart_series_start_date(1, chart, calendar.iloc[0]['start']) == '2026-03-13'
    assert build_chart_series(1, chart, 1066) == [[0, 24], [7, 25], [109, 968], [114, 1066]]
    pd.testing.assert_frame_equal(daily, written)


def test_written_archive_and_scrape_both_stop_at_event_end():
    from pipeline_utils import build_chart_series, chart_series_start_date

    daily = pd.DataFrame({'tid': [1], 'T': [0], 'cum_regs': [90]})
    written = pd.DataFrame({'tid': [1, 1], 'T': [2, 0], 'cum_regs': [90, 99]})
    summary = pd.DataFrame({'tid': [1], 'family': ['Synthetic Open'],
                            'tournament_year': [2026], 'last_reg': ['2026-07-06']})
    calendar = pd.DataFrame({'tid': [1], 'start': [pd.Timestamp('2026-07-01')],
                             'end': [pd.Timestamp('2026-07-05')]})
    scrape = _scrape([('2026-07-05', '2026 Synthetic Open', 95, 90, 5),
                      ('2026-07-06', '2026 Synthetic Open', 99, 94, 5)])
    chart = sj.extend_chart_daily(daily, scrape, summary, calendar, written_daily=written)
    assert chart_series_start_date(1, chart, calendar.iloc[0]['start']) == '2026-07-04'
    assert build_chart_series(1, chart, 99) == [[0, 90], [1, 95]]


def test_post_event_verification_updates_latest_counts_without_backdating_curves():
    from corpus.scrape_curves import scrape_curves

    before = _scrape([('2026-06-30', '2026 World Open, top 6 sections', 968, 968, 0),
                      ('2026-07-05', '2026 World Open, top 6 sections', 1066, 1066, 0)])
    after = pd.concat([before, _scrape([
        ('2026-11-02', '2026 World Open, top 6 sections', 1111, 1067, 44)])], ignore_index=True)
    summary = pd.DataFrame({'tid': [1], 'family': ['World Open top 6 sections'],
                            'tournament_name': ['2026 World Open, top 6 sections'],
                            'tournament_year': [2026], 'final_count': [1111]})
    calendar = pd.DataFrame({'tid': [1], 'start': [pd.Timestamp('2026-07-01')],
                             'end': [pd.Timestamp('2026-07-05')]})
    daily = pd.DataFrame({'tid': [1], 'T': [10], 'cum_regs': [900]})
    lookup = sj.counts_by_edition(sj.latest_by_edition(after))
    assert lookup[('World Open, top 6 sections', 2026)] == {'net': 1067, 'gross': 1111, 'wd': 44}
    pd.testing.assert_frame_equal(sj.extend_chart_daily(daily, before, summary, calendar),
                                  sj.extend_chart_daily(daily, after, summary, calendar))
    pd.testing.assert_frame_equal(scrape_curves(before, summary, calendar, set()),
                                  scrape_curves(after, summary, calendar, set()))
    assert sj.scrape_daily_series(after, 'World Open, top 6 sections', 2026, 1111,
                                   end_date='2026-07-05') == ([[0, 968], [5, 1066]], '2026-06-30')
