# Opportunity Radar V2 — Quality, Lifecycle and Source Monitoring

Updated: 2026-11-30

## Implemented in this build

### 1. Opportunity information completeness

Each returned opportunity is decorated with a deterministic quality score (0–100), quality level, label and reasons.

The score measures whether the record contains useful, verifiable fields:

- Publisher authority (official, association, platform, community).
- Independent publisher domains; multiple pages on the same domain do not count as independent corroboration.
- Registration start, registration deadline and result announcement date.
- Participation format and physical venue.
- Participation scope, category, eligibility, benefits and an original evidence snippet.
- Extraction confidence.

This is a completeness score, not a truth score, popularity score or recommendation to apply. Low-scoring leads remain available for verification and are not automatically deleted.

### 2. Lifecycle and hardware exhibition evidence

The backend derives a concise lifecycle label from explicit title-stage terms and the three tracked dates. It does not add opening/bootcamp/full-program dates to the calendar.

Possible labels include registration not started, registration open, registration closed, awaiting results, results/competition ended, work submission, preliminary, semifinal, final and showcase. When only one registration date is available, the label explicitly says the other date is unverified instead of guessing that registration is open.

Hardware exhibition status is yes, no, unknown or not applicable. The UI prefers the backend result and exposes the matching source phrase as a tooltip. No explicit statement means unknown; an online-only event is not applicable.

### 3. Per-source scan monitoring

The source_scan_attempts table records one result per source per scan:

- status (ok, blocked_or_failed, failed)
- fetched document count and opportunity count
- error count and error excerpt
- duration and start/finish timestamps

The diagnostics endpoint calculates a rolling success rate over the latest 10 attempts. After at least five attempts, a source below 70% success is marked degraded. Attempt history is retained for 90 days. A successful empty feed fetch and a search query with no relevant results are recorded as successful checks, not as source failures or sources that were never scanned.

### 4. WeChat media/community discovery

Six verified RSS feeds were added through the public WeChat2RSS bridge:

- 机器之心
- 量子位
- 新智元
- 极客公园
- Datawhale
- 集智俱乐部

The collector keeps the original mp.weixin.qq.com article URL and labels these as media/community discovery sources. They are not treated as the organiser or as official confirmation. The event extractor requires an explicit date, registration/call-for-entry signal or notice title before a WeChat media article can become a formal opportunity. General news, product coverage and funding stories remain in the discovery history but do not pollute the opportunity list.

### 5. Public social-search leads

Six additional WeChat/Xiaohongshu searches use domain-restricted public index results and stable post URLs. They preserve the public post URL and can enter the separate unverified catalog-lead list only; they do not sync directly to the calendar. Login pages, challenge pages, unrelated hosts and generic search-result URLs are rejected.

## Ordering and display

The radar retains the user's priority order: offline first, Shenzhen second, explicit hardware exhibition third, then completeness score and deadline. Calendar sync continues to use only registration start, registration deadline and result announcement date. Lifecycle and completeness are compact card metadata; evidence is expandable.

## Verification

- Python radar tests cover scoring, lifecycle, hardware evidence, per-source attempts and registry entries.
- Frontend tests cover the completeness explanation, lifecycle display, source health and rolling success rate.
- npm run build validates the production frontend.
- Windows Release must be rebuilt after all code changes, then the running desktop app and backend must be switched together so their version/config fingerprint handshake matches.
