# Cricket AI Pro — GitHub-only deployment

The production app keeps three distinct prediction features:
- **Pre-Toss AI prediction:** neutral baseline, calculated before toss by averaging the four possible toss outcomes.
- **Post-Toss AI prediction:** recalculated for the actual/selected toss winner and bat/field decision.
- **Ilmi / Abjad prediction:** the separate Urdu-name, Abjad, captain, venue, Hijri-date and time compatibility calculation in the frontend.

The application now also includes a separate checkpoint-based AI scenario model for eligible live matches. It is an additional model alongside the existing user-trained Google Colab model; the original model, its files, weights, feature schema, and existing pre/post-toss predictions remain unchanged. The new model works only at fixed completed-over checkpoints (T20: 6/10/15/20; ODI: 10/20/30/40/50), not ball by ball. It precomputes first-innings score/wicket scenarios after a confirmed toss, target-conditioned chase scenarios once the first innings target is known, and a live probability only when the provider supplies a reliable exact-checkpoint scorecard snapshot. If the competition or scorecard is unsupported or incomplete, the new model abstains and the existing prediction remains visible.

## Refresh
- Frontend/data hosting: GitHub Pages.
- GitHub Actions scheduled fixture refresh: **every 15 minutes** (UTC; GitHub may delay scheduled starts). The schedule is intentionally kept at 15 minutes.
- Normal primary feed: one Highlightly `/matches` request per scheduled run, using the Actions secret `SECONDARY_API_KEY`. At 96 scheduled runs/day, the normal path uses up to 96 Highlightly requests/day.
- If Highlightly is unavailable or returns unusable data, Cricket Live Line Advance is tried as the backup using `RAPIDAPI_KEY`. The backup fetches one page and, when the provider reports a second page, makes one additional request. If the backup also fails, CricketData `currentMatches` is used as the emergency fixture fallback. Emergency fallback is not blocked by the hourly enrichment limit, so the site can still refresh when upstream providers fail.
- Optional CricketData enrichment is separate from emergency fallback. It runs only when Cricket Live Line Advance is the active feed, and only on scheduled runs during minute 00–14 of each UTC hour; the :15, :30, and :45 runs skip it. In that hourly slot it can make at most one `currentMatches` request and one `match_info` request for one active fixture missing toss details (up to 48 enrichment requests/day in the normal case). When CricketData itself is the emergency fixture provider, extra `match_info` calls are disabled to protect its free daily quota. Manual runs and push-triggered runs skip optional enrichment.
- Quota planning: normal Highlightly usage is up to 96 requests/day. If Highlightly is down and the backup is needed on every run, Cricket Live Line Advance can use up to 192 requests/day (96 runs × 2 pages); check the RapidAPI plan allowance for that failure scenario. These are separate provider quotas. The 15-minute schedule is not reduced to manage optional enrichment.
- Head-to-head and recent venue-form statistics are computed locally from the existing 2024–2026 match history, so they do not consume provider quota. Important model boundary: the current trained CatBoost/LightGBM runtime consumes 11 features, including venue name, toss decision and toss-winner identity; it does not consume the separate toss-stats artifact or the calculated venue-form columns. Those extra statistics must not be described as influencing predictions until a model-schema change is separately trained and validated. Weather is a separate optional context source and is not fed into the trained predictor. The ground directory contains 238 records marked verified; weather is attached only when an exact, unambiguous venue/alias match resolves to one of those verified records.
- CricketDatabase was evaluated as a possible toss/venue source. Its free key allows 50 calls/day but does not include the live-match endpoints; live data requires its Match Week plan. It is therefore not enabled as a free live-toss provider. See [official plan matrix](https://cricketdatabase.com/documentation/guides/plans) and [pricing](https://cricketdatabase.com/pricing).
- Existing CatBoost/LightGBM ensemble and Elo fallback calculations are mirrored in the workflow generator. It precomputes a neutral pre-toss baseline and four post-toss scenarios for each fixture, which the existing modal UI reads from a JSON snapshot.
- The separate checkpoint scenario candidate is trained by the dedicated model-research workflow and published as a versioned GitHub Actions artifact. The Pages snapshot job downloads that artifact and adds a distinct `checkpoint_ai_prediction` field to each eligible fixture; the browser displays it in a separate model panel. The legacy `ai_prediction` field and its model artifacts are not overwritten.
- The checkpoint panel shows first-innings scenario tables after toss, target-conditioned chase tables after a target is available, exact-checkpoint live probabilities when scorecard data is reliable, separate Elo points/probability, and historical accuracy/log-loss/Brier metrics. Historical model-performance metrics are not match-specific win probabilities.
- The runtime uses sample-counted team/opponent/venue profiles with competition/format fallback. It does not infer a score from a partial over: only exact completed-over snapshots are eligible. DLS/revised targets, incomplete/abandoned matches, and unsupported competitions remain unavailable rather than receiving fabricated probabilities.
- Runs are serialized to avoid concurrent provider requests. A manual workflow dispatch uses the same fixture-provider fallback chain but skips optional CricketData enrichment.

## Configure Pages
Repository Settings → Pages → Build and deployment → Source: **GitHub Actions**. Confirm the `SECONDARY_API_KEY`, `RAPIDAPI_KEY`, and `CRICKETDATA_API_KEY` Actions secrets are configured for the providers you use.

## Feed coverage note
Each run requests the Riyadh-local current date from Highlightly. The backup requests the UTC today-to-tomorrow date range, up to 100 items per page, and fetches every reported page (currently up to 2). The frontend displays all returned fixtures (live, upcoming, finished; T10, domestic, and international) and only removes duplicate match IDs. If the backup provider reports more than 2 pages, any page fails, pagination metadata changes between requests, the fetched count differs from the provider total, or IDs are missing/duplicated, that backup refresh is rejected and the fallback chain continues; the previous published snapshot is left untouched if all providers fail.

## Model artifacts preserved (immutable)
- `cricket_ensemble_modern.joblib`
- `latest_elo_ratings.joblib`
- `category_mappings.joblib`
- `toss_stats.joblib`

Workflow verifies the tracked Git blob SHA of all four files. They are not retrained or rewritten. Historical match data and ground data are also retained because prediction calculations, venue resolution and feed display depend on them.


### Team identity and provider aliases

All provider-to-model team aliases are maintained in `data/team_aliases.json` and shared by the browser and scheduled prediction pipeline. Matching removes known competition suffixes and normalizes punctuation, but preserves men's/women's identity and avoids fuzzy prefix matches. Short result aliases are accepted only when they uniquely identify one of the two teams in that fixture. Add new aliases to the shared registry and cover them with the Python and browser regression tests.


## Optional match context (isolated from AI predictions)

The scheduled refresh creates `data/match_context.json` as a separate sidecar. It does not modify `data/matches.json` prediction values, model artifacts, training data, or the CatBoost/LightGBM feature schema.

- **Weather:** fetched from Open-Meteo for the match hour, using only exact venue matches in the verified 238-ground registry. The per-venue forecast cache has a 45-minute TTL and the script caps fresh venue lookups per run. Open-Meteo's no-key endpoint is free only for non-commercial use (up to 10,000 calls/day); CC BY 4.0 attribution is required. If the site/app is commercial or ad-supported, obtain the appropriate Open-Meteo commercial licence before enabling this feed.
- **Playing XI:** only an explicit provider field such as `playingXI` / `playing_xi` is passed through. A generic `teamInfo` or squad list is never relabeled as a confirmed XI.
- **Pitch report and player availability:** only explicit provider-supplied pitch/injury/availability fields are passed through. If the connected fixture providers do not supply them, the sidecar marks them unavailable. No scraping, guessing, or false confirmation is used.
- **Important:** this is a data/context publication step, not a model upgrade. These fields must not influence prediction probabilities until there is verified coverage, historical training data, a new feature schema, chronological backtesting, calibration review, and a separate approved release.

## Advanced model research (draft only)

The isolated research pipeline is separate from production inference. Its scope is locked in `data/model_scope.json`:
- International ODI only (no domestic ODI/List A).
- International T20.
- Only T20 leagues already recognized by the existing Cricket AI Pro code.
- Test cricket, T10, The Hundred, new fixture feeds, and new competitions are excluded.

The research feature pipeline derives chronological, as-of-match features from historical ball-by-ball data, including team Elo/form/H2H, venue and toss tendencies, innings-phase scoring and wickets, batting/bowling rates, player contribution summaries, partnerships, extras, chase/defend tendencies, and rest-day workload. Same-day match results are not allowed to leak into another same-day prediction.

The research workflow compares a retrained 11-feature baseline with the advanced CatBoost/LightGBM candidate using an older training period, a separate calibration period, and a later untouched test period. Results are reported by format, gender, and T20 league. Only segments that pass the conservative out-of-sample checks can be recommended for the advanced candidate; unvalidated segments remain on the current production model.

Historical ball-by-ball archives are sourced from **Cricsheet** (https://cricsheet.org/) under the **Open Data Commons Attribution License 1.0 (ODC-BY 1.0)**. Raw archives are downloaded only inside the research workflow; they are not added to the live fixture feed. Current competitions without verified Cricsheet historical coverage are explicitly listed in `data/model_scope.json` and remain on the current production model until a reliable historical source is available.

**Release boundary:** this research workflow does not modify the live prediction path, production model artifacts, fixtures, teams, leagues, providers, website, or scheduler. A candidate is not promoted automatically.
