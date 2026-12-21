"""
Daily scraper for CCA tournament entry counts from chessaction.com.

Scrapes every open-season tournament (this season and any later one CCA has
listed) from the CCA index page, extracting:
  - Index counts from "Entry List [NNN]", normalized with the event's entry list
  - Withdrawal counts from entry list HTML ("N Active [+M Withdrawn]")
  - Active counts (gross minus withdrawals)
  - Event dates (start/end) directly from CCA listings
  - State/location

The index may show active or gross counts. A lightweight second pass reads
the event's own entry list to obtain gross = active + withdrawn. An unreadable
list retains the observed index count and records a mismatch warning.

World Open: only 3 sub-events are tracked (Under 13, top 6 sections,
lower sections). All others (G/7, G/10, Blitz, Action, etc.) are dropped.

Tournament dates are synced to output/tournament_metadata.csv so the
predictor always reflects the official CCA schedule.
"""

import os
import re
import sys
import time
import csv
import json
import logging
import hashlib
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit, parse_qs

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from scraper_utils import rate_limit

# Entry-list code table lives in fees/codes.py (single home); the JS mirror
# worker/src/entrylist_codes.mjs is pinned by tests/test_entrylist_codes_parity.
from fees.codes import ENTRY_LIST_CODES  # noqa: F401
# __file__-derived paths do not survive relocation into a package (P7);
# the repo-level constants are the truth.
from shared.clock import today_iso
from shared.editions import split_edition_name
from shared.paths import OUTPUT_DIR, PROJECT_DIR  # noqa: F401
from shared.season import CURRENT_SEASON
# CCA name -> canonical family name: single source of truth in tournament_aliases.py
from tournament_aliases import CCA_CANONICALIZE as CCA_FAMILY_ALIASES  # noqa: F401
from tournament_aliases import cca_family

from scrapers.metadata_sync import META_PATH, sync_metadata  # noqa: F401

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)

# Transient failures worth retrying on
RETRY_EXCEPTIONS = (
    requests.RequestException,
    ValueError,  # raised when regex matches 0 tournaments (endpoint/page changed)
)

# ---------------------------------------------------------------------------
# Retry / circuit-breaker settings
# ---------------------------------------------------------------------------
MAX_RETRY_ATTEMPTS = 5
RETRY_BASE_DELAY = 2          # seconds; delays: 2, 4, 8, 16, 32
CIRCUIT_BREAKER_THRESHOLD = 3  # consecutive full-pipeline failures before exit

CSV_PATH = os.path.join(OUTPUT_DIR, "daily_scrape.csv")
# Re-anchored at main() entry (P7) so a long-lived import cannot hold a
# stale date; module-level value serves direct function callers.
TODAY = today_iso()

# World Open sub-events to KEEP as separate rows
WO_KEEP_PATTERNS = re.compile(r'under\s*13|top\s+6\s+sections|lower\s+sections', re.IGNORECASE)

def to_family(name):
    """Strip year prefix from CCA tournament name and apply canonical aliases."""
    return cca_family(name)


# ── CCA entry list URL codes ─────────────────────────────────────────────
# Maps lowercase family name fragments to the short code used in CCA's
# entry list URLs: /advlists/CCA/CCA_{CODE}{YY}/CCA_{CODE}{YY}_alp_n.html
# Withdrawal pattern from CCA entry list HTML pages
_WD_PATTERN = re.compile(
    r'(\d+)\s+Active\s+Players?\s*\[\s*\+?\s*(\d+)\s+Withdrawn\s*\]',
    re.IGNORECASE,
)
_ACTIVE_ONLY_PATTERN = re.compile(
    r'(\d+)\s+Active\s+Players?',
    re.IGNORECASE,
)

ENTRY_LIST_URL_TEMPLATE = (
    'https://www.chessaction.com/tournaments/advlists/CCA/'
    'CCA_{code}{yy}/CCA_{code}{yy}_alp_n.html'
)

# CCA tournament-list data source. The chessaction.com homepage renders its
# tournament cards by POSTing to this AJAX endpoint; the vendor id is baked
# into the site's own JS (3 = Continental Chess Association) and length=-1
# means "all rows". We hit it directly because the former
# /CCA/index.php?vendor=... page now 302-redirects to the generic homepage
# (which carries no tournament list), which is what broke the 2026-06-03 run.
CCA_TOURLIST_URL = 'https://www.chessaction.com/ajaxFrontGetTourListNew.php'
CCA_VENDOR_ID = 3

# Extract per-card: link, name, start date, end date, state, entry count.
_INDEX_PATTERN = re.compile(
    r'<a href="(tournaments/index\.php\?view=[^"]+tid=[^"]+)">([^<]+)</a>'
    r'.*?<div class="text-muted small">'
    r'([A-Z][a-z]{2} \d{1,2}, \d{4})\s*-\s*([A-Z][a-z]{2} \d{1,2}, \d{4})'
    r'\s*(?:&nbsp;\s*)*State:\s*([^<]+?)\s*</div>'
    r'.*?Entry List \[(\d+)\]',
    re.DOTALL,
)


def _derive_entry_list_code(tournament_name):
    """Derive the CCA entry list URL code from a tournament name.

    Checks longer patterns first to avoid substring false positives
    (e.g., 'chicago open blitz' must match before 'chicago open').
    """
    name_lower = re.sub(r'^\d{4}\s+', '', tournament_name).strip().lower()
    # Sort patterns longest-first so more specific matches win
    for pattern in sorted(ENTRY_LIST_CODES, key=len, reverse=True):
        if pattern in name_lower:
            return ENTRY_LIST_CODES[pattern]
    # Fallback: initials of significant words
    words = re.findall(r'[a-z]+', name_lower)
    skip = {'the', 'of', 'and', 'in', 'at', 'for', 'a', 'an'}
    return ''.join(w[0].upper() for w in words if w not in skip) or None


def _create_session():
    """Create a requests session with retry logic for entry list fetches."""
    session = requests.Session()
    retries = Retry(total=2, backoff_factor=0.5, status_forcelist=[500, 502, 503])
    session.mount('https://', HTTPAdapter(max_retries=retries))
    session.headers.update({
        'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) Chrome/131.0.0.0',
        'Accept': 'text/html,*/*',
    })
    return session


def _entry_list_url(tournament):
    """Entry-list page URL for one scraped edition, or None without a code.

    Prefer the event-specific link captured from its index card. Legacy callers
    without that link use the code table. Its two-digit year is the edition's own:
    the 2027 Atlantic City
    Open lives at CCA_ACO27, not under whichever season the run happens in.
    """
    observed = tournament.get('entry_list_url')
    if observed:
        parts = urlsplit(observed)
        query = parse_qs(parts.query, keep_blank_values=True)
        if (parts.scheme != 'https'
                or parts.netloc not in {'chessaction.com', 'www.chessaction.com'}
                or parts.path != '/tournaments/advance_entry_list.php'
                or parts.fragment or set(query) != {'tid'} or len(query['tid']) != 1
                or not re.fullmatch(r'[A-Za-z0-9_+/=-]{1,128}', query['tid'][0])):
            raise ValueError('Untrusted event entry-list URL')
        return observed
    code = _derive_entry_list_code(tournament['name'])
    if not code:
        return None
    return ENTRY_LIST_URL_TEMPLATE.format(code=code, yy=str(tournament['year'])[-2:])


# The index card and the entry-list page refresh at slightly different
# times, so a few entries of drift is normal. A gap beyond this means the
# page belongs to another event (the 2026 Congress read the Class list).
MISMATCH_TOLERANCE_ABS = 5
MISMATCH_TOLERANCE_PCT = 0.05
MISMATCH_PATH = os.path.join(OUTPUT_DIR, "scrape_mismatches.json")


class ObservedCounts(tuple):
    """Preserve the two-count caller contract and attach verified cohort metadata."""

    def __new__(cls, active, withdrawn, html):
        obj = super().__new__(cls, (active, withdrawn))
        ids = set(re.findall(r'id=["\']#bname_(\d+)["\']', html))
        obj.observed_at = None
        obj.cohort_hash = None
        if len(ids) == active + (withdrawn or 0):
            hashed = sorted(hashlib.sha256(i.encode()).hexdigest() for i in ids)
            obj.observed_at = datetime.now(timezone.utc).isoformat()
            obj.cohort_hash = hashlib.sha256('\n'.join(hashed).encode()).hexdigest()
        return obj


def _fetch_entry_list(session, url, *, empty_wrapper=None):
    """(active, withdrawn) off one entry-list page; withdrawn is None when the
    page shows only an active count. Returns None when the page is missing,
    unreadable, or carries no count."""
    try:
        resp = session.get(url, timeout=10, allow_redirects=False)
    except requests.RequestException:
        return None
    time.sleep(0.3)  # rate limit
    # CCA may not generate a roster file until the first registration.
    # Only an explicit empty event page can explain that specific 404.
    if resp.status_code == 404 and empty_wrapper is not None:
        return ObservedCounts(0, 0, empty_wrapper)
    if resp.status_code != 200 or len(resp.text) < 1000:
        return None
    if urlsplit(url).path == '/tournaments/advance_entry_list.php':
        # CCA's per-event wrapper names its generated alphabetical list. Read
        # that strict same-site path without running the page's JavaScript.
        declarations = re.findall(r'\balpnewfilename\s*=\s*([^;\r\n]*)', resp.text)
        targets = set()
        for declaration in declarations:
            path = re.fullmatch(
                r'(["\'])(advlists/CCA/([A-Za-z0-9_]{1,80})/\3_alp_n\.html)\1\s*',
                declaration,
            )
            if not path:
                return None
            targets.add(path.group(2))
        # CCA repeats this assignment for several page layouts. Every
        # declaration must resolve to the same validated target.
        if len(targets) != 1:
            return None
        empty = (re.search(r'<h5\b[^>]*>\s*No participants have (?:been )?registered '
                           r'for this event yet\.?\s*</h5>', resp.text)
                 and '#bname_' not in resp.text and not _ACTIVE_ONLY_PATTERN.search(resp.text))
        return _fetch_entry_list(session, 'https://www.chessaction.com/tournaments/' + targets.pop(),
                                 empty_wrapper=resp.text if empty else None)
    wd_match = _WD_PATTERN.search(resp.text)
    if wd_match:
        return ObservedCounts(int(wd_match.group(1)), int(wd_match.group(2)), resp.text)
    active_match = _ACTIVE_ONLY_PATTERN.search(resp.text)
    if active_match:
        return ObservedCounts(int(active_match.group(1)), None, resp.text)
    if (re.search(r'>\s*No participants have been registered for this event yet\.\s*<', resp.text)
            and not re.search(r'id=["\']#bname_\d+', resp.text)):
        return ObservedCounts(0, 0, resp.text)
    return None


def _counts_agree(index_count, list_count):
    gap = abs(index_count - list_count)
    return gap <= MISMATCH_TOLERANCE_ABS or gap <= MISMATCH_TOLERANCE_PCT * index_count


def _write_mismatches(mismatches):
    """Persist today's index-vs-entry-list disagreements for the validation
    gate (validation/scrape.py), which runs in a later CI step."""
    os.makedirs(os.path.dirname(MISMATCH_PATH), exist_ok=True)
    with open(MISMATCH_PATH, "w") as f:
        json.dump({"date": TODAY, "mismatches": mismatches}, f, indent=2)


def scrape_withdrawals(tournaments):
    """
    Hit each tournament's CCA entry list page to get withdrawal counts.

    Adds 'withdrawal_count' and 'active_count' keys to each tournament dict.
    Uses plain requests (no Selenium) — each page is a small static HTML fetch.

    The entry list overrides the index count when either its active or gross
    count agrees within tolerance. A page that disagrees, is missing, or cannot be read
    leaves the index count in place (withdrawal_count=0) and is recorded in
    output/scrape_mismatches.json so the validation gate warns about it.

    World Open editions require an event-specific link: the legacy code table
    otherwise maps every section group to the same WO page.
    """
    session = _create_session()
    print("\n── Scraping withdrawal counts from entry list pages ──")

    # Track pages already fetched to avoid hitting the same one twice
    fetched_cache = {}  # entry-list url -> (active, withdrawn) or None
    mismatches = []

    for t in tournaments:
        url = _entry_list_url(t)
        t.pop('count_observed_at', None)
        t.pop('count_cohort_hash', None)
        t['withdrawal_count'] = 0
        t['active_count'] = t['entry_count']

        if not url:
            continue

        # A name-derived WO URL does not identify a section group. Use only
        # links captured from the individual card, and fetch only tracked groups.
        name_lower = t['name'].lower()
        if 'world open' in name_lower and (not t.get('entry_list_url')
                                          or not WO_KEEP_PATTERNS.search(t['name'])):
            continue

        if url not in fetched_cache:
            fetched_cache[url] = _fetch_entry_list(session, url)
        counts = fetched_cache[url]

        if counts is None:
            logger.warning("No readable entry list for %s (%s); keeping index count %d",
                           t['name'], url, t['entry_count'])
            mismatches.append({'tournament': t['name'], 'url': url,
                               'index_count': t['entry_count'], 'entry_list_count': None})
            continue

        active, withdrawn = counts
        list_gross = active + (withdrawn or 0)
        if ((list_gross == 0 and t['entry_count'] != 0)
                or not (_counts_agree(t['entry_count'], list_gross)
                        or _counts_agree(t['entry_count'], active))):
            logger.warning("Entry list %s shows %d entries but the CCA index shows %d for %s; "
                           "the page likely belongs to another event. Keeping the index count.",
                           url, list_gross, t['entry_count'], t['name'])
            mismatches.append({'tournament': t['name'], 'url': url,
                               'index_count': t['entry_count'], 'entry_list_count': list_gross})
            continue

        t['active_count'] = active
        # Active-only pages cannot prove a larger gross registration set.
        # Explicit withdrawal totals replace the index count below; an unknown
        # withdrawal total leaves that index count unchanged.
        cohort_gross = list_gross if withdrawn is not None else t['entry_count']
        if getattr(counts, 'cohort_hash', None) and list_gross == cohort_gross:
            t['count_observed_at'] = counts.observed_at
            t['count_cohort_hash'] = counts.cohort_hash
        if withdrawn is not None:
            t['withdrawal_count'] = withdrawn
            # Entry list is authoritative once it agrees with the index card.
            t['entry_count'] = list_gross
            print(f"  {t['name']:<40s}  {active} active + {withdrawn} withdrawn")

    _write_mismatches(mismatches)
    # ── Invariant validation ──
    # Ensure active_count <= entry_count and active + withdrawn == entry
    repaired = 0
    for t in tournaments:
        ec, ac, wd = t['entry_count'], t['active_count'], t['withdrawal_count']
        if ac > ec:
            # Withdrawal scraper returned aggregate totals for a shared page;
            # revert to index-page gross count as the per-event truth.
            t['active_count'] = ec
            t['withdrawal_count'] = 0
            repaired += 1
        elif ec > 0 and ac + wd != ec:
            # Recompute withdrawal as the difference
            t['withdrawal_count'] = ec - ac
            repaired += 1
    if repaired:
        print(f"  Repaired {repaired} count invariant violations (active + wd != gross)")

    total_wd = sum(t['withdrawal_count'] for t in tournaments)
    print(f"  Total withdrawals found: {total_wd}")
    return tournaments


def _parse_index(html, first_season=None):
    """Parse a CCA tournament-list HTML response into tournament dicts.

    Pure function (no network) so it can be regression-tested against a
    captured response. Each dict carries name, year, url, start/end date
    (ISO), state, and entry_count.

    Keeps every edition from `first_season` (default: the current season) on.
    Until 2026-09-17 this kept only cards carrying the literal "2026", so the
    nine 2027 events CCA was already taking entries for never left the scraper.
    The edition's year is the one in its name; a card named without a year
    takes the year it starts in.
    """
    first_season = CURRENT_SEASON if first_season is None else int(first_season)
    tournaments = []
    for match in _INDEX_PATTERN.finditer(html):
        rel_url, name, start_date, end_date, state, count = match.groups()
        start = datetime.strptime(start_date.strip(), '%b %d, %Y')
        family, year = split_edition_name(name)
        if year is None:
            year = start.year
            name = f"{year} {family}"
        if year < first_season:
            continue
        full_url = f'https://www.chessaction.com/{rel_url}'.replace('&amp;', '&')
        start_iso = start.strftime('%Y-%m-%d')
        end_iso = datetime.strptime(end_date.strip(), '%b %d, %Y').strftime('%Y-%m-%d')
        tournament = {
            'name': name.strip(),
            'year': year,
            'url': full_url,
            'start_date': start_iso,
            'end_date': end_iso,
            'state': state.strip(),
            'entry_count': int(count),
        }
        # This link belongs to the same card, so split World Open events keep
        # their own list instead of sharing a name-derived static URL.
        entry_link = re.search(
            r'href=["\'](tournaments/advance_entry_list\.php\?tid=[A-Za-z0-9_+/%=-]+)["\']',
            match.group(0),
        )
        if entry_link:
            entry_url = 'https://www.chessaction.com/' + entry_link.group(1)
            expected_tid = parse_qs(urlsplit(full_url).query).get('tid')
            if parse_qs(urlsplit(entry_url).query).get('tid') != expected_tid:
                raise ValueError('Event entry-list URL does not match its tournament card')
            tournament['entry_list_url'] = entry_url
        tournaments.append(tournament)
    return tournaments


def _fetch_tourlist_html(session, timeout=30):
    """Fetch the raw CCA tournament-list HTML, returning the response text.

    Two egress paths, selected at runtime:

    * Direct (default, used for local runs): POST the chessaction AJAX endpoint.
      Works from residential IPs and from Cloudflare's edge.
    * Proxy (used in CI): if CCA_PROXY_URL is set, GET it with the shared-secret
      X-Proxy-Key header instead. A Cloudflare Worker replays the same POST from
      a non-blocked egress. This exists because chessaction.com now 403-blocks
      GitHub Actions' Azure IP ranges, which breaks a direct fetch from CI.

    Raises for any non-2xx status (incl. a 403 from either path) so the caller's
    retry / circuit-breaker logic still fires — fail loud, never fake.
    """
    proxy_url = os.environ.get('CCA_PROXY_URL')
    if proxy_url:
        print(f"Fetching CCA tournament list via proxy: {proxy_url}")
        resp = session.get(
            proxy_url,
            headers={'X-Proxy-Key': os.environ.get('CCA_PROXY_KEY', '')},
            timeout=timeout,
        )
    else:
        print(f"Fetching CCA tournament list (direct): {CCA_TOURLIST_URL}")
        resp = session.post(
            CCA_TOURLIST_URL,
            data={'vendor_search': CCA_VENDOR_ID, 'length': '-1'},
            headers={'X-Requested-With': 'XMLHttpRequest'},
            timeout=timeout,
        )
    resp.raise_for_status()
    return resp.text


def scrape_index(max_retries=3, backoff=15):
    """
    Fetch the CCA tournament list and extract every open-season tournament with
    its name, year, URL, dates, state, and entry count in a single pass.

    Pulls the homepage's AJAX data source (ajaxFrontGetTourListNew) rather than
    rendering the page, which sidesteps the AJAX load race and the /CCA/ ->
    homepage redirect. In CI the fetch is routed through a Cloudflare Worker
    proxy (CCA_PROXY_URL) because chessaction.com 403s GitHub's IP ranges; see
    _fetch_tourlist_html. Retries up to max_retries with backoff.
    """
    session = _create_session()
    for attempt in range(1, max_retries + 1):
        try:
            rate_limit(min_delay=1.0, max_delay=2.0)
            print(f"Fetching CCA tournament list (attempt {attempt}/{max_retries})")
            html = _fetch_tourlist_html(session)

            tournaments = _parse_index(html)
            if not tournaments:
                raise ValueError(
                    "Regex matched 0 tournaments — endpoint response may have changed"
                )

            seasons = sorted({t['year'] for t in tournaments})
            print(f"Found {len(tournaments)} tournaments for {seasons}")
            return tournaments

        except RETRY_EXCEPTIONS as e:
            print(f"  Attempt {attempt} failed: {e}")
            if attempt < max_retries:
                print(f"  Retrying in {backoff}s...")
                time.sleep(backoff)
            else:
                raise


def consolidate_world_open(tournaments):
    """
    Keep only 3 World Open sub-events (Under 13, top 6 sections, lower sections)
    as separate rows. Drop all other WO variants entirely.
    """
    result = []
    for t in tournaments:
        is_wo = 'world open' in t['name'].lower()
        if is_wo:
            # Only keep the 3 tracked sub-events
            if WO_KEEP_PATTERNS.search(t['name']):
                result.append(t)
            # else: drop silently (G/7, G/10, Blitz, Action, Women, etc.)
        else:
            result.append(t)
    return result


def load_existing_csv():
    """Load existing daily_scrape.csv, return list of dicts.

    Backfills active_count and withdrawal_count for older rows that
    predate those columns.
    """
    if not os.path.exists(CSV_PATH):
        return []
    with open(CSV_PATH, 'r', newline='') as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        if 'active_count' not in r or not r.get('active_count'):
            r['active_count'] = r.get('entry_count', '0')
        if 'withdrawal_count' not in r or not r.get('withdrawal_count'):
            r['withdrawal_count'] = '0'
    return rows


CSV_FIELDS = ['date', 'tournament_name', 'entry_count', 'active_count', 'withdrawal_count', 'url',
              'count_observed_at', 'count_cohort_hash']


def save_csv(rows):
    """Write rows back to daily_scrape.csv."""
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    with open(CSV_PATH, 'w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def update_csv(tournaments):
    """
    Merge today's scraped data into the CSV. Idempotent: if today's row
    already exists for a tournament, update it rather than duplicating.
    """
    existing = load_existing_csv()

    # Older scrapes discarded the year when the source title omitted it.
    # A matching title and tournament URL identify the same source edition.
    edition_names = {}
    for tournament in tournaments:
        family, year = split_edition_name(tournament['name'])
        if year is not None:
            source = (family, tournament['url'])
            if edition_names.setdefault(source, tournament['name']) != tournament['name']:
                raise ValueError(f"Conflicting edition names for {source}")

    index = {}
    for row in existing:
        source = (row['tournament_name'], row['url'])
        row['tournament_name'] = edition_names.get(source, row['tournament_name'])
        key = (row['date'], row['tournament_name'])
        if key in index and row != index[key]:
            raise ValueError(f"Conflicting scrape observations for {key}")
        index[key] = row

    # Upsert today's data
    for t in tournaments:
        key = (TODAY, t['name'])
        index[key] = {
            'date': TODAY,
            'tournament_name': t['name'],
            'entry_count': str(t['entry_count']),
            'active_count': str(t.get('active_count', t['entry_count'])),
            'withdrawal_count': str(t.get('withdrawal_count', 0)),
            'url': t['url'],
            'count_observed_at': t.get('count_observed_at', ''),
            'count_cohort_hash': t.get('count_cohort_hash', ''),
        }

    all_rows = sorted(index.values(), key=lambda r: (r['date'], r['tournament_name']))
    save_csv(all_rows)
    return all_rows


def print_comparison(all_rows):
    """Print today's counts vs yesterday's (if available)."""
    yesterday = (date.today() - timedelta(days=1)).isoformat()

    today_rows = {r['tournament_name']: r for r in all_rows if r['date'] == TODAY}
    yesterday_data = {r['tournament_name']: int(r['entry_count'])
                      for r in all_rows if r['date'] == yesterday}

    print(f"\n{'='*82}")
    print(f"  DAILY SCRAPE SUMMARY — {TODAY}")
    print(f"{'='*82}")
    print(f"  {'Tournament':<36s} {'Gross':>6s} {'Active':>7s} {'WD':>4s} {'Delta':>8s}")
    print(f"  {'-'*36} {'-'*6} {'-'*7} {'-'*4} {'-'*8}")

    for name in sorted(today_rows.keys()):
        r = today_rows[name]
        gross = int(r['entry_count'])
        active = int(r.get('active_count', gross))
        wd = int(r.get('withdrawal_count', 0))
        if name in yesterday_data:
            delta = gross - yesterday_data[name]
            delta_str = f"+{delta}" if delta >= 0 else str(delta)
        else:
            delta_str = "new"
        wd_str = str(wd) if wd > 0 else ""
        print(f"  {name:<36s} {gross:>6d} {active:>7d} {wd_str:>4s} {delta_str:>8s}")

    for name in sorted(yesterday_data.keys()):
        if name not in today_rows:
            print(f"  {name:<36s} {'GONE':>6s} {'':>7s} {'':>4s} {'':>8s}")

    print(f"{'='*82}")
    print(f"  Total tournaments scraped: {len(today_rows)}")
    total_wd = sum(int(r.get('withdrawal_count', 0)) for r in today_rows.values())
    if total_wd > 0:
        print(f"  Total withdrawals across all tournaments: {total_wd}")
    print()


def run_scrape_pipeline():
    """
    Execute the full scrape-consolidate-save pipeline once.
    Returns normally on success; raises on any failure.
    """
    logger.info("Scraping CCA tournaments for %s ...", TODAY)

    # Step 1: Extract all data from the tournament-list endpoint
    tournaments = scrape_index()
    if not tournaments:
        raise ValueError("No open-season tournaments found on CCA index page.")

    for t in tournaments:
        logger.info("  %s  %s - %s  [%d]",
                    t['name'].ljust(45), t['start_date'], t['end_date'], t['entry_count'])

    # Step 2: Scrape withdrawal counts from entry list pages
    scrape_withdrawals(tournaments)

    # Step 3: Filter World Open to only Under 13, top 6, lower sections
    consolidated = consolidate_world_open(tournaments)
    logger.info("Filtered to %d rows (kept 3 WO sub-events, dropped others)", len(consolidated))

    # Step 4: Update daily_scrape.csv (idempotent)
    all_rows = update_csv(consolidated)
    logger.info("Saved to %s", CSV_PATH)

    # Step 5: Sync dates to tournament_metadata.csv
    logger.info("── Metadata sync ──")
    sync_metadata(consolidated)

    # Step 6: Print comparison
    print_comparison(all_rows)


def main():
    global TODAY
    TODAY = today_iso()
    consecutive_failures = 0

    for attempt in range(1, MAX_RETRY_ATTEMPTS + 1):
        try:
            logger.info("Pipeline attempt %d/%d", attempt, MAX_RETRY_ATTEMPTS)
            run_scrape_pipeline()
            logger.info("Pipeline succeeded on attempt %d", attempt)
            return  # success — exit

        except RETRY_EXCEPTIONS as exc:
            consecutive_failures += 1
            delay = RETRY_BASE_DELAY * (2 ** (attempt - 1))
            logger.warning(
                "Attempt %d/%d failed (%s: %s). Retrying in %ds...",
                attempt, MAX_RETRY_ATTEMPTS, type(exc).__name__, exc, delay,
            )

            # Circuit breaker check
            if consecutive_failures >= CIRCUIT_BREAKER_THRESHOLD:
                logger.critical(
                    "CIRCUIT BREAKER: %d consecutive pipeline failures. "
                    "Aborting to avoid repeated load on target site.",
                    consecutive_failures,
                )
                sys.exit(2)

            if attempt < MAX_RETRY_ATTEMPTS:
                time.sleep(delay)

        except Exception as exc:
            # Non-retryable error — fail immediately
            logger.error("Non-retryable error: %s: %s", type(exc).__name__, exc)
            sys.exit(1)

    # Exhausted all retries
    logger.error(
        "All %d retry attempts exhausted. Scrape failed.", MAX_RETRY_ATTEMPTS
    )
    sys.exit(1)


if __name__ == '__main__':
    main()
