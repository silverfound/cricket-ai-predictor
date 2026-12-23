# Advanced Cricket AI model research — first evaluation

Status: research candidate only. Nothing in this report has been promoted to production.

## Locked scope

- International ODI only.
- International T20.
- T20 leagues already recognized by the existing Cricket AI Pro code.
- Excluded: Test, domestic ODI/List A, T10, The Hundred, new fixtures, new teams, and new competitions.

The existing website, fixtures, provider integrations, scheduler, Apps Script automation, and production prediction artifacts remain unchanged.

## Historical data coverage

The research workflow downloaded official Cricsheet JSON archives and accepted 13,420 completed matches:

| Scope | Usable matches |
|---|---:|
| International ODI | 3,142 |
| International T20 | 5,829 |
| Existing T20 leagues | 4,449 |
| **Total** | **13,420** |

The 13 T20 leagues with verified archive coverage are Big Bash League, Women's Big Bash League, Bangladesh Premier League, Caribbean Premier League, Women's Caribbean Premier League, Indian Premier League, International League T20, Lanka Premier League, Major League Cricket, Nepal Premier League, Pakistan Super League, SA20, and Women's Premier League.

Current competitions observed in Cricket AI Pro without verified Cricsheet historical ball-by-ball coverage:
- Oman D20 League
- Super 90 League
- D3 T20 Trophy
- National T20 Silver League
- BCB D3 Trophy T20

These competitions remain on the existing production model until a reliable historical source is available. The list is also maintained in `data/model_scope.json`.

The current app's live feed is used for fixtures and scores, but a verified live delivery-by-delivery stream is not currently wired into prediction inference. This research therefore improves pre-match prediction using historical ball-by-ball features; a live over-by-over win-probability model needs a verified live ball-by-ball source before it can be trained and safely evaluated.

Data attribution: Cricsheet (https://cricsheet.org/), Open Data Commons Attribution License 1.0 (ODC-BY 1.0). Raw archives are downloaded only inside the research workflow, not added to the live fixture feed.

## Feature coverage

The advanced feature pipeline currently builds 157 chronological features, including:
- Team Elo, recent form, H2H, and competition-specific form.
- Venue scoring and batting-first tendencies; toss winner and decision.
- Runs, wickets, run rate, bowling economy, wickets, dot-ball and boundary rates.
- Powerplay, middle-over, and death-over scoring and wickets.
- Recent player contribution aggregates: batting strike rate, top-batter output, bowling wickets/economy.
- Partnership scoring and partnership run rate.
- Bowling extras, wides, and no-balls.
- Chase/defend tendencies, batting-first win rates, rest days, and recent workload.

Features are calculated as of each match date. Same-day match results are not allowed to leak into another same-day prediction.

## Evaluation method

- Train period: before 2024-01-01.
- Calibration period: calendar year 2024.
- Final untouched test period: 2025-01-01 onward.
- Test matches: 3,239.
- Comparison: a retrained 11-feature CatBoost/LightGBM baseline versus the 157-feature candidate, using identical chronological data splits and separate calibration on 2024.

The original production model artifacts were not used for test metrics because their historical training cutoff is not documented in the repository. This avoids accidentally evaluating a model on matches it may already have seen. Therefore these figures measure the feature-engineering experiment against a fair retrained baseline, not a direct replay of every historical production prediction.

## Overall results

| Metric | 11-feature baseline | 157-feature candidate |
|---|---:|---:|
| Accuracy | 64.90% | 66.04% |
| Log loss | 0.6161 | 0.5971 |
| Brier score | 0.2144 | 0.2071 |
| ROC AUC | 0.7142 | 0.7329 |

The candidate improves the aggregate metrics, but aggregate improvement alone is not enough to replace the production model.

## Results by format

| Format | Test matches | Baseline log loss | Candidate log loss | Baseline Brier | Candidate Brier |
|---|---:|---:|---:|---:|---:|
| International ODI | 401 | 0.5907 | 0.6192 | 0.2054 | 0.2179 |
| International T20 | 1,943 | 0.5715 | 0.5398 | 0.1940 | 0.1814 |
| T20 leagues | 895 | 0.7241 | 0.7115 | 0.2629 | 0.2581 |

The global candidate regresses on ODI. A separately regularized 69-feature ODI specialist was also tested on the same 401 ODI test matches and did not improve over its retrained baseline:
- ODI specialist baseline: log loss 0.6443, Brier 0.2276, accuracy 60.60%.
- ODI specialist candidate: log loss 0.6516, Brier 0.2311, accuracy 60.60%.

**Decision:** retain the current production model for all ODI matches. No experimental ODI candidate is routed to production.

## Validated candidate routes

Only segments where the candidate improves log loss and Brier score without an excessive accuracy regression are selected.

| Segment | Route |
|---|---|
| T20 International — men's | Advanced candidate |
| T20 International — women's | Advanced candidate |
| Bangladesh Premier League | Advanced candidate |
| Caribbean Premier League | Advanced candidate |
| Indian Premier League | Advanced candidate |
| SA20 | Advanced candidate |
| International ODI — all | Current production |
| Big Bash League | Current production |
| Women's Big Bash League | Current production |
| International League T20 | Current production |
| Major League Cricket | Current production |
| Nepal Premier League | Current production |
| Pakistan Super League | Current production |
| Other or data-limited existing T20 leagues | Current production |
| Five competitions without verified Cricsheet coverage | Current production |

PSL and NPL showed lower log loss/Brier but failed the conservative accuracy-drop threshold, so they are not selected. BBL, WBBL, ILT20, and MLC showed material regression and remain on the current model.

The generated route map is included in the workflow report and candidate artifact. Competition-specific routing takes precedence over broader defaults.

## Release gate

- Latest source validation and unit tests: green.
- Historical data download and candidate training: green.
- Candidate artifacts are retained as a research workflow artifact only.
- Production model files and inference path have not been changed.
- No automatic promotion or merge is performed.

The candidate is not globally production-ready. Only the validated T20 International and selected T20 league segments are recommended for a future, separately approved integration. All other segments continue using the current production model.


## Checkpoint scenario engine — final requirement, not yet implemented

The user-approved design is a separate scenario-probability engine, not a ball-by-ball predictor.

- T20 checkpoints only: 6, 10, 15, 20 overs.
- ODI checkpoints only: 10, 20, 30, 40, 50 overs.
- After toss: precompute first-innings win probabilities for multiple possible score/wicket combinations at each checkpoint.
- At innings break: use the actual first-innings total/target to calculate fresh chase probabilities for multiple score/wicket combinations at the same checkpoints.
- At each checkpoint in the match, display the corresponding probability from a reliable scorecard snapshot. No delivery-by-delivery feed or prediction is required.
- At the completed final checkpoint, use the actual result when known.
- Fancy/over sections align to these exact checkpoints; this is not a promise of market outcomes.

This is a specification only. The current 157-feature candidate remains a pre-match research model. The checkpoint engine still needs separate implementation, historical state training, chronological match-grouped evaluation, calibration, edge-case tests, and an isolated production integration proposal. No production code or artifacts have been changed.
