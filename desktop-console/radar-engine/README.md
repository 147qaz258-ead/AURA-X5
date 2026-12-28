# Personal Timeline — China-first Robotics Opportunity Radar

A separate, local-first discovery engine that prioritizes mainland-China opportunities and globally accessible online programmes that can create product exposure, industry connections, incubation, collaboration or career paths.

It deliberately expands beyond robotics competitions:

- robotics / embodied-AI competitions and challenges
- AI and developer hackathons
- expos, conferences, forums and workshops
- demo days, roadshows and project showcases
- hardware / deep-tech accelerators and incubators
- open-source programmes and community calls
- internship and recruitment opportunities
- media, creator and project-submission calls

## Safety and data boundaries

- The radar uses a **separate development database**: radar-engine/data/radar_dev.sqlite3.
- It does not open, migrate, modify or import into `.runtime/data/timeline.db`.
- It reads public pages only. It does not log in, bypass paywalls, evade anti-bot controls or submit forms.
- Every candidate retains its evidence URL and a source snippet.
- A candidate is **pending human review** by default. The parser does not treat an inferred date as a confirmed deadline.
- A deadline is parsed only when a date appears near an explicit deadline phrase. Otherwise it stays unknown.
- Source failures are visible in scan records; a failed source is not silently counted as scanned successfully.

## Current MVP

- Configured source registry in config/sources.json.
- HTML, RSS, Atom, XML sitemap and JSON API fetchers (including public GitHub repository search).
- Same-domain link following with a strict per-source limit.
- SQLite discovery ledger, URL de-duplication, content hashes and scan history.
- Rule-based opportunity classification, event-date/deadline separation, and extraction of eligibility, benefits and mainland-China locations when explicit evidence is present.
- Single-flight scan execution to prevent overlapping manual and scheduled scans.
- FastAPI endpoints and a local dashboard with a China-first / global-online participation filter.
- Versioned runtime handshake: the desktop client verifies service version, API contract, source-registry SHA-256 and source counts before trusting an existing process.
- Per-source diagnostics: scan freshness, access failures, discovery yield, confirmed opportunities and unresolved catalog leads.
- Automatic background scans every 6 hours by default; the first scan runs on startup when no recent non-empty scan exists.
- Review controls: pending / accepted / rejected.
- Tests for extraction, deduplication, review preservation, scan failures, source-health classification and backend version mismatches.

## Windows setup

Use a working Python 3.11+ environment. On this workstation the Anaconda interpreter is:

    $py = "D:\app\anaconda\python.exe"
    Push-Location .\radar-engine
    & $py -m pip install -e ".[dev]"
    Pop-Location

If you use another environment, replace $py with that interpreter. Do not use a broken Python shim earlier in PATH.

## Run

From the repository root:

    $py = "D:\app\anaconda\python.exe"
    Push-Location .\radar-engine
    & $py -m radar_engine.cli init
    & $py -m radar_engine.cli scan
    & $py -m radar_engine.cli serve --host 127.0.0.1 --port 8786
    Pop-Location

Then open http://127.0.0.1:8786/ .

To scan one source:

    & $py -m radar_engine.cli scan --source ieee-icra-competitions

The API binds to loopback by default. Do not expose it to a public network without adding authentication and a deployment review.

Automatic scanning defaults to every 6 hours. Set `RADAR_SCAN_INTERVAL_MINUTES` to a value from 60 to 10080 to change the interval, or set `RADAR_SCHEDULER_ENABLED=0` to disable the background scheduler. Maintenance scans can still be triggered through the local `POST /api/scans` endpoint; the desktop workflow does not depend on manual scanning.

## V2 active discovery

The existing scheduler automatically runs enabled search sources together with the fixed source registry. Eight query topics cover Shenzhen and mainland competitions, hackathons, exhibits, incubation, industry collaboration and internships. Year placeholders are expanded per scan. Search results are stored as raw leads and are never converted directly into opportunities. Relevant links are fetched as public HTML, checked by the existing extractor and identity engine, and linked to source evidence. Unrelated search results and blocked pages remain in the discovery ledger. No AI credentials are required.

Default provider: experimental Bing RSS (RADAR_SEARCH_PROVIDER=bing_rss). Live checks showed unrelated results, so these are rejected and recorded as degraded search quality. Do not interpret an empty result set as proof no opportunities exist.

Alternative provider: set RADAR_SEARCH_PROVIDER=brave and RADAR_BRAVE_API_KEY in the environment of the radar service. This uses the official Brave Search API and may incur usage charges; it is not automatically enabled. Search key is not persisted in the database. This provider has fixture tests, not credentialed live validation.

New government sources are directory-only, with links filtered for relevant notices. Their configured region does not imply the event venue. External search result fetches reject local/private addresses and nonstandard ports, cap redirects and document bytes; this is defense-in-depth, not a sandbox for hostile websites. No login or CAPTCHA bypass.

## API

- GET /api/version (service version, API contract and loaded source-registry fingerprint)
- GET /api/health
- GET /api/diagnostics (source health, freshness, scan yield and scheduler state)
- GET /api/scheduler (automatic scan status and next run)
- GET /api/sources
- POST /api/scans with optional {"source_ids":["devpost-ai"]}
- GET /api/scans and GET /api/scans/{scan_id}
- GET /api/discoveries
- GET /api/opportunities?category=hackathon&deadline_status=open&review_status=pending&q=robot
- PATCH /api/opportunities/{id}/review with {"status":"accepted","note":"checked against organizer page"}

## Source quality

The source registry mixes official organiser/government pages, established event platforms, media and developer communities. The trust_level field distinguishes publisher authority. Source health now tracks each source attempt, a rolling 10-attempt success rate, last successful scan and error details; a source is marked degraded after at least five attempts when its success rate falls below 70%. Search queries that successfully return no relevant events are recorded as no-result checks, not source failures. A platform or media listing is a discovery lead, not the final authority: verify eligibility, deadline, fees, format, prize and rights on the organiser's own page before acting.

The registry currently contains 67 configured sources, with 61 enabled and 6 disabled (including 8 search topics, 7 bounded event catalogs, a dedicated ActivityXing Shenzhen adapter, 6 WeChat media/community RSS feeds and 6 WeChat/Xiaohongshu public social-search sources). The ActivityXing adapter uses public event pages only, canonicalizes event IDs, extracts structured event and ticket metadata, fetches detail pages sequentially, and stops when the site signals a soft rate limit. The WeChat feeds are retrieved through the public WeChat2RSS bridge; they preserve original mp.weixin.qq.com article URLs, are marked as platform/community discovery sources rather than event organisers, and require original-page verification. Separate Sogou WeChat and Xiaohongshu public-index adapters retain only stable public post URLs as unverified catalog leads; they never become calendar events directly. The six additions are China University Intelligent Robot Creative Competition, China Robotics and AI Competition, CAA Robotics Competition and Training, China Robotics Industry Development Alliance, Asia Robotics Industry Chain Expo roadshow, and the Meituan Embodied Intelligence Challenge. Explicitly overseas in-person sources (FIRST, Automate, HANNOVER MESSE, automatica, European Robotics Forum and MassRobotics) are disabled by default. CES remains enabled as a separately tracked user target; the dashboard hides overseas in-person opportunities in its preferred view.

## Known MVP limitations

- Extraction is rule-based, not an LLM judgement. It will miss JavaScript-only pages, images/PDF-only notices, private social feeds and pages requiring login.
- A listing page may contain multiple events; this MVP stores page-level candidates and same-site event links rather than pretending every card has been fully understood. Some dates, eligibility rules, benefits and locations will remain marked for manual verification when the page does not label them clearly.
- No event is automatically added to the Personal Timeline calendar. Human verification is required; explicit calendar sync is the next integration milestone.
- This is a useful first collector, not a claim of exhaustive internet coverage.

