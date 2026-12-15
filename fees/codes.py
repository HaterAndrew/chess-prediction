"""Single home for CCA tournament code tables.

There are TWO code systems plus one probe heuristic — they are related but
NOT projections of one table, and this file deliberately keeps them separate
rather than inventing a false unification:

- FAMILY_TO_CODE: family display name -> chesstour.com FLYER code (the
  <code><yy>.htm page that carries the fee schedule). Owner of record for
  merge_fees' fee fill and the tests' data<->code parity gate.
- ENTRY_LIST_CODES: lowercase scraped tournament name (including spelling
  variants) -> chessaction.com ENTRY-LIST code (uppercase; a different
  namespace: Chicago Open is "chio" on chesstour but "CHI" on chessaction).
  Mirrored in worker/src/entrylist_codes.mjs; tests/test_entrylist_codes_parity
  keeps Python and JS in lockstep.
- FLYER_PROBE_CODES: blind-discovery probe list scrape_fees tries against
  chesstour URLs when chessevents discovery comes up empty. A heuristic, not
  a mapping — changing it changes network behavior, so it moved here verbatim.

Before the 2026-07-30 decomposition these lived in validate_fees.py,
scrape_entries.py, and scrape_fees.py respectively and drifted independently
(audit v5 "fee-table unification"). The legacy module attributes still exist
(re-imports), so monkeypatching call sites keep working.
"""

from tournament_aliases import canonicalize_family

# family display name -> chesstour flyer code.
FAMILY_TO_CODE = {
    "Atlantic City Open": "aco",
    "Atlantic Open": "ao",
    "Bradley Open": "brad",
    "Central California Open": "cco",
    "Chicago Open": "chio",
    # Separate blitz flyer, verified at chiob26.htm; never use the main fee.
    "Chicago Open Blitz": "chiob",
    "Cleveland Open": "clev",
    "Continental Open": "cono",
    "Indianapolis Open": "io",
    "Kings Island Open": "kio",
    "Los Angeles Open": "lao",
    "Midwest Class Championships": "mwcc",
    "New York State Championship": "nysc",
    "Pittsburgh Open": "pit",
    "Pacific Coast Open": "pco",
    "National Chess Congress": "ncc",
    "Liberty Bell Open": "lbo",
    "Golden State Open": "gso",
    "Mid-America Open": "mao",
    "Chicago Class": "chcc",
    "Southern Class": "scc",
    "World Open": "wo",
    "World Open top 6 sections": "wo",
    "North American Open": "nao",
    "Boston Chess Congress": "bcc",
    # v5 Cat F: the 2026 flyers say ecc = Eastern CLASS (Oct 16), ecco =
    # Eastern Chess CONGRESS (Oct 23). The old "Eastern Chess Congress: ecc"
    # pairing failed merge_fees' +/-3-day date cross-check every week —
    # silently, because the unmapped/mismatched skip carried no warning.
    "Eastern Class Championships": "ecc",
    "Eastern Chess Congress": "ecco",
    # v5 follow-up: eo verified from the eo22/eo23/eo24 flyer URLs already in
    # tournament_fees.csv; naob follows the side-event blitz convention
    # (aob/conob/eccob/...). Neither 2026 flyer is published yet — the mapping
    # waits for it, and the +/-3-day date cross-check guards a wrong guess.
    "Eastern Open": "eo",
    "North American Blitz Championship": "naob",
    "Continental Class": "ccc",
    "Hartford Open": "ho",
    "New York State Open": "nyso",
    "DC International": "dci",
    "DC Open": "dco",
    "World Open lower sections": "wolower",
    "World Open Under 13 Championship": "wu",
    # Verified 2026-10-03 from the live 2026 flyers: swcc26 ("17th annual
    # Southwest Class Championships"), gwo26 ("10th annual George Washington
    # Open") and wcc26 ("33rd annual Western Class Championships"). Their 2027
    # editions were the open events still showing no fee.
    "Southwest Class Championships": "swcc",
    "George Washington Open": "gwo",
    "Western Class Championships": "wcc",
    # The 2027 listing separates the senior and age-group events. Keep the
    # older combined export family for its own editions.
    "New York State Senior Championship With Young Adult Mi": "nyssc",
    "New York State Senior Championship": "nyssc",
    "New York State High School Championship": "nyssc-highschool",
    # The separate official nyssc26-k8.htm flyer is for grades K-8.
    "New York State Scholastic Championships Grades K-8": "nyssc-k8",
    "Saratoga Tournament Of-The-Ages Open": "nytoa",
    # Verified 2026-10-04 from the live 2026 flyers: so26 ("Southern Open"),
    # woam26 ("5th annual World Open Amateur"), wosa26 ("16th annual World
    # Open Senior Amateur") and wowc26 ("15th annual World Open Women's
    # Championship"). Each is a Game/90 event with its own entry fee.
    "Southern Open": "so",
    "World Open Amateur": "woam",
    "World Open Senior Amateur": "wosa",
    "World Open Womens Championship": "wowc",
}

# Flyer codes that exist on chesstour.com but deliberately map to no family:
# blitz and quick-chess side events. Their flyers state a fee, but no card
# shows a side event (shared/side_events.py), so nothing reads it. The parity
# test in tests/test_scrape_fees.py fails when a scraped code is neither
# mapped above nor listed here, so a newly discovered flyer cannot fall
# through silently (v5 Cat F).
UNMAPPED_CODES = {
    "aob", "conob", "eccob", "kiob", "laob", "mwccb", "pcob",
    # Posted 2026-07-29, caught by the parity test on the 2026-07-31 fees
    # run: Eastern Open Blitz and National Chess Congress Blitz.
    "eob", "nccb",
    # Restored 2026-10-04 with the flyers the weekly rewrite had dropped:
    # Chicago Class Blitz, World Open Action (G/30), Blitz, Game/10, Game/7
    # Blitz and Game/50. eccb26 is the Eastern Class Blitz Championship.
    "chccb", "woac", "wob", "woq", "woseven", "wog50", "eccb",
    "lbob", "swccb",
    # 2027 blitz flyers for Atlantic City Open, Mid-America Open and Western Class.
    "acob", "maob", "wccb",
}


# Public 2027 flyers and the edition registry use separate senior/age-group
# names; historical senior exports retain their combined, truncated label.
SENIOR_FAMILY_TRANSITION = (
    2027,
    "New York State Senior Championship With Young Adult Mi",
    "New York State Senior Championship",
)

# Blind-discovery probe list (moved verbatim from scrape_fees.TOURNAMENT_CODES).
# The parked discrepancies vs FAMILY_TO_CODE were resolved 2026-07-31 by
# probing chesstour.com/<code>26.htm live:
#   "lib" 404s, "lbo" is the live Liberty Bell flyer — FAMILY_TO_CODE was
#     right; the probe list carried a dead code.
#   "scc" flyer titles itself "Southern Class" — the stale "Southern
#     California Chess" annotation was wrong, mapping confirmed.
#   "cco" flyer titles itself "Central California Open" — the "Cherry
#     Blossom" annotation was wrong, mapping confirmed.
#   "pho"/"uso"/"lvo"/"dc" all 404 with no mapped family (DC Open's
#     authoritative code is "dco") — removed; a newly posted event reaches
#     the scraper through blind discovery from the chessevents listing.
# swcc/gwo/wcc added 2026-10-03: the chessevents listing never surfaced those
# flyers, so no edition of the three ever reached tournament_fees.csv.
FLYER_PROBE_CODES = [
    "wo", "chio", "nao", "lbo", "ncc", "aco", "scc",
    "eo", "ao", "cco", "swcc", "gwo", "wcc",
]

# lowercase scraped tournament name (incl. spelling variants) ->
# chessaction.com entry-list code. Mirror: worker/src/entrylist_codes.mjs.
ENTRY_LIST_CODES = {
    "new york state scholastic championships grades k-8": "NYSSC",
    "atlantic city open": "ACO",
    "atlantic open": "AO",
    "world open": "WO",
    "chicago open blitz": "COB",
    "chicago open": "CHI",
    "chicago class": "CHCC",
    "liberty bell open": "LBO",
    "george washington open": "GWO",
    "golden state open": "GSO",
    "pacific coast open": "PCO",
    "pittsburgh open": "PIT",
    "cleveland open": "CLEV",
    "bradley open": "BRAD",
    "dc international": "DCI",
    "dc open": "DCO",
    "hartford open": "HO",
    "new york state championship": "NYSC",
    "new york state open": "NYSO",
    "southern open": "SO",
    "central california open": "CCO",
    "national chess congress": "NCC",
    "north american open": "NAO",
    "eastern open": "EO",
    "los angeles open": "LAO",
    "mid-america open": "MAO",
    "mid america open": "MAO",
    "new york open": "NYO",
    "kings island open": "KIO",
    # CCA_ECC is the Eastern CLASS list and CCA_ECCO the Congress (verified
    # live 2026-10-20 for both 25 and 26). The old "congress: ECC" pairing
    # fed the Class event's count into the Congress row all of 2026. The
    # same probe found CHCC/WCC/SWCC/SCC/NAB live where CC/WC/SWC and the
    # initials fallback 404ed (withdrawals silently read as zero).
    "eastern chess congress": "ECCO",
    "eastern class": "ECC",
    "western class": "WCC",
    "national open": "NO",
    "las vegas open": "LVO",
    "southwest class": "SWCC",
    "southern class": "SCC",
    "north american blitz": "NAB",
    "boston chess congress": "BCC",
}


def flyer_code_for(family, table=None):
    """Flyer code for a family, trying its canonical spelling when the raw
    name has no entry ("Eastern Chess Congress (in New Jersey)" and the
    comma/no-comma World Open names). `table` lets callers pass their own
    module attribute so monkeypatched tables keep working."""
    table = FAMILY_TO_CODE if table is None else table
    return table.get(family) or table.get(canonicalize_family(family))
