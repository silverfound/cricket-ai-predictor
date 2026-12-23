# Advanced Cricket Prediction Model — Master Blueprint

## 1. Scope lock

This project improves the prediction model only. It must not change the existing fixtures, match list, team list, league list, data-provider configuration, website/UI, scheduler, Apps Script automation, deployment workflow, or unrelated product behaviour.

Supported competitions and formats:
- Men's and women's One Day Internationals (ODI) only. Domestic List A / domestic ODI competitions are excluded.
- Men's and women's T20 Internationals.
- T20 leagues already represented in the existing application and match feed. Do not add competitions or feeds as part of this model project.

Explicitly excluded:
- Test cricket (all forms).
- Domestic ODI / List A.
- New leagues, teams, fixture feeds, or providers.
- Any assumption that a feature is available when the current feed does not supply it.

The video supplied during discussion was an illustrative example only. It is not a model, source of rules, or source of numeric thresholds. Do not copy its league-specific figures or encode its examples as universal rules.

## 2. Engineering principles

1. Preserve the current production model and its artifacts until a replacement has passed offline evaluation and an explicit release decision.
2. Build all new work on an isolated feature branch and draft PR.
3. No production model artifact is overwritten during experimentation.
4. Every feature must be available as-of the prediction timestamp. Never use post-match information in pre-match predictions.
5. Missing, stale, contradictory, or low-confidence inputs must be represented explicitly; never fabricate or silently infer them.
6. Separate format and competition context. International T20 and franchise/league T20 must not be treated as interchangeable without evidence.
7. Evaluate chronologically, not with random train/test splitting.
8. Compare against the current production baseline using identical eligible matches.
9. Do not claim improvement unless reproducible evaluation demonstrates it.
10. Keep runtime cost and inference latency compatible with the existing scheduled prediction workflow.

## 3. Analysis domains and candidate features

All features below are candidates, not promises that every data source currently exists. Each feature must pass source-availability, timestamp, coverage, leakage, and value checks before activation.

### A. Match identity and competition context
- Format: ODI International, T20 International, or an already-supported T20 league.
- Gender / competition category where reliably available.
- Match stage, scheduled overs, innings, neutral/home/away context.
- Competition-specific baseline scoring and wicket rates.
- Season and competition strength, with shrinkage for small samples.

### B. Team strength and form
- Recency-weighted team strength and Elo-style ratings.
- Separate batting, bowling, and overall strength ratings.
- Format-specific and competition-context ratings.
- Recent form over multiple windows (for example 5/10/20 matches), with sample-size and opponent-strength adjustment.
- Home/away/neutral performance.
- Chasing versus defending performance.
- Rest days, travel/load indicators only when reliable data exists.
- Strength of schedule and opponent quality.

### C. Batting intelligence
- Runs, balls, strike rate, boundary rate, dot-ball rate.
- Phase-specific performance: powerplay, middle overs, death overs.
- Top/middle/lower-order contributions.
- Partnership and wicket-loss patterns.
- Performance against pace/spin and bowling styles where delivery data supports it.
- Handedness matchups only with verified player metadata.
- Pressure and chase-context performance, adjusted for opposition and venue.
- Expected contribution and uncertainty for the available batting lineup.

### D. Bowling intelligence
- Wickets, economy, strike rate, dot-ball and boundary-concession rates.
- Phase-specific performance and role suitability.
- Pace/spin and style matchups where verified.
- Bowling combinations and overs allocation patterns.
- Death-over execution and powerplay wicket-taking.
- Expected wickets and runs conceded, with uncertainty.

### E. Player and lineup intelligence
- Player form with recency decay and opponent/context adjustment.
- Career and format/competition-specific skill estimates.
- Player availability and confirmed playing XI only when provider-confirmed.
- Batting position, bowling role, workload, and role changes when supported.
- Replacement impact and lineup continuity.
- Shrink sparse player samples toward team/competition priors.

### F. Toss and innings strategy
- Toss winner and decision, if confirmed.
- Historical decision value conditioned on format, venue, weather/dew, and team strength.
- Bat-first versus chase performance, adjusted for selection bias.
- Toss must not be treated as a universal advantage.

### G. Venue, pitch, and environment
- Venue identity resolution and aliases.
- Format-specific venue scoring and wicket distributions.
- First-innings and chase baselines.
- Boundary dimensions/pitch characteristics only when sourced reliably.
- Weather, rain interruptions, humidity, temperature, wind, and dew only when available and time-aligned.
- Venue samples must be size-adjusted; do not overfit small samples.

### H. Ball-by-ball and innings phase intelligence
- Powerplay, middle-over, and death-over run/wicket rates.
- Over-by-over scoring, dot balls, boundaries, wickets, extras.
- Last 3/5/10-over trends with context, not raw momentum assumptions.
- Partnerships, wickets in hand, resources remaining, required rate.
- Batter/bowler matchup sequences and bowling changes where delivery data exists.
- Innings projection distributions, not only a single expected score.

### I. Live match state (only if current feed supports it)
- Current score, wickets, overs/balls, target, required rate.
- Current batter/bowler and confirmed changes.
- Remaining resources, partnership state, recent overs.
- Dynamic win probability with calibrated uncertainty.
- Live updates must use only events received by the prediction timestamp; stale scorecards must lower confidence or suppress updates.

### J. Psychological-bias and decision-quality controls
These are model governance controls, not claims that psychology can be directly measured:
- Avoid favourite-team, reputation, recency, crowd/popularity, and overconfidence bias.
- Do not let one over or one recent result dominate without statistical evidence.
- Track model confidence separately from team popularity or market sentiment.
- Detect unusual inputs and distribution shifts.
- Do not convert narrative labels into features unless objectively defined and validated.

### K. Data quality and uncertainty
- Missingness indicators and source timestamps.
- Player/team/venue identity confidence.
- Duplicate, contradictory, delayed, and out-of-range record checks.
- Provider/source reliability and coverage monitoring.
- Out-of-distribution detection.
- Prediction abstention / low-confidence flags when inputs are insufficient.

## 4. Model architecture candidates

Use a modular architecture; do not add every algorithm by default.

1. Baseline: current production model, frozen and reproducible.
2. Ratings layer: format/competition-aware Elo or related dynamic ratings.
3. Tabular learners: current CatBoost and LightGBM, with carefully versioned feature schemas.
4. Statistical layer: calibrated logistic / generalized additive or hierarchical models where they provide stable, interpretable signals.
5. Innings/run model: expected runs and wicket distributions for relevant innings states, if ball-by-ball coverage supports it.
6. Checkpoint scenario model: separate from pre-match model; trained from historical innings/scorecard states and queried only at the specified over checkpoints. It does not require a live ball-by-ball event stream.
7. Ensemble: combine only models that improve out-of-time validation and calibration.
8. Calibration: probability calibration fitted on a temporally separate calibration period.
9. Monitoring: data drift, feature drift, calibration drift, missingness, and model performance.

Do not force a single shared model across ODI International, T20 International, and T20 leagues if separate or hierarchical models perform better. Competition-specific models must use enough data and be protected against sparse-sample overfit.

## 5. Evaluation and release gates

### Data splitting
- Chronological train / validation / calibration / final test windows.
- No random split for primary evaluation.
- Group duplicate or repeated records for the same match.
- All historical features must be computed as-of the match start / prediction timestamp.
- Report results separately for ODI International, T20 International, and each sufficiently represented existing T20 league; also report a weighted overall view.

### Metrics
- Accuracy (secondary; threshold-dependent).
- Log loss (primary probability quality).
- Brier score.
- Calibration curve / expected calibration error.
- ROC-AUC as a supplementary ranking metric.
- Coverage and abstention rate.
- Segment metrics by format, competition, gender where applicable, venue coverage, and data completeness.

### Acceptance gates
- Same match cohort and same prediction cutoff for baseline and candidate.
- No leakage in features or splits.
- Candidate must improve primary probabilistic metrics or demonstrate a documented, statistically credible trade-off.
- No material regression in any supported format/competition segment without explicit review.
- Reproducible training, evaluation, and artifact metadata.
- CI green and model artifact integrity verified.
- Production replacement remains a separate, explicit release decision.

## 6. Implementation sequence

1. Inventory current feature schema, training data, model artifacts, prediction entry points, and available ball-by-ball sources.
2. Build a data coverage matrix by format, competition, season, team, player, venue, and field.
3. Implement a point-in-time feature pipeline with strict leakage tests.
4. Add features in measured groups, recording source and coverage for each.
5. Build reproducible chronological backtests and probability calibration.
6. Compare candidates with the frozen production baseline.
7. Add live-state modelling only if current feeds provide reliable ball-by-ball updates.
8. Prepare a draft PR with evaluation evidence; do not merge or deploy a model replacement until the user explicitly approves the final release.

## 7. Required artifacts before production replacement

- Versioned feature schema and data dictionary.
- Data coverage and source-quality report.
- Reproducible training script/configuration.
- Chronological backtest report with baseline comparison.
- Calibration report.
- Leakage and data-quality tests.
- Model card documenting scope, limitations, and known blind spots.
- Rollback instructions and immutable candidate artifact.
- CI evidence showing all required checks green.

## 8. Current repository observations to verify during implementation

The initial repository review found existing CatBoost and LightGBM prediction artifacts, Elo-related logic, a historical match archive, and a separate match-context sidecar. Some context values (such as weather) are not automatically model features merely because they exist in a sidecar. The exact feature schema, training provenance, historical delivery coverage, and supported competition labels must be re-verified from source before implementation.

This blueprint is a scope and engineering contract. It does not assert that every candidate feature is currently available or already integrated.


## 9. Verified baseline audit (2026-12-23)

The existing main-branch GitHub Actions validation log confirms:
- Current ensemble artifacts are CatBoost and LightGBM; each exposes 11 trained input features.
- The 11 shared features are: match type, team1, team2, venue, toss decision, team1 Elo, team2 Elo, toss winner identity, team1 recent form, team2 recent form, and head-to-head team1 ratio.
- The current inference code calculates two additional venue-form columns, but they are not in either trained model's 11-feature schema. The separate toss-statistics artifact is loaded but is not used as a model feature.
- Weather, playing XI, pitch report, and availability are published in a separate context sidecar; the sidecar explicitly says model inputs are unchanged.
- The 2024–2026 historical summary contains 7,233 rows: T20 5,212; ODM 744; MDM 651; ODI 508; Test 117; IT20 1. The current summary records expose date, teams, winner, gender, match type, venue, and city, but no competition ID, team type, innings, player, or delivery-level fields.
- Consequently, this summary archive alone cannot safely distinguish International ODI from domestic List A/ODM, nor identify which T20 league/International T20 a historical row belongs to. It is not sufficient by itself to train the full requested feature set.
- Existing Elo backtest currently includes Test and combines ODI with ODM after normalization. That evaluation is not the final accepted evaluation for this project's scope; new backtests must exclude Test and domestic ODI and must separate International T20 from existing T20 leagues.
- Existing main-branch baseline CI and deployment passed before this branch. The current PR is documentation/diagnostics only and must not deploy or replace model artifacts.

### Data gate before model training

A read-only ball-by-ball source audit must establish:
- exact competition/team-type fields and values;
- coverage by International ODI, International T20, and each T20 league already present in the current app;
- match, innings, delivery, player, venue, toss, and result field availability;
- date range, missingness, duplicate match IDs, and source update cadence;
- whether historical records can be joined to existing fixtures and teams without fuzzy identity guesses.

If the source does not contain reliable competition/team-level metadata, ODI rows with ambiguous status must be excluded from International ODI training rather than guessed. T20 rows with ambiguous competition type must be held out until they can be classified. The production fixture list itself remains unchanged; only model eligibility/prediction is in scope.


## 10. Ball-by-ball source findings

A read-only GitHub Actions audit of the existing TigZig SQL endpoint succeeded on 2026-12-23. For 2024–2026 it returned 1,236,199 deliveries across 3,867 match groups:
- International ODI: 350 men's + 221 women's matches.
- International T20: 1,728 men's + 1,219 women's matches.
- IPL: 219 men's club matches.
- The endpoint's match_info table exposes match/team/gender/season/date/venue/event/toss/result/team_type fields, while the delivery table is available for phase and player analysis.
- This free endpoint audit did not return BBL, PSL, BPL, CPL, ILT20, WBBL, or other franchise league groups. It is therefore useful for internationals and IPL, but insufficient as the sole ball-by-ball source for every current T20 league.

Cricsheet's official match-data catalogue is a stronger candidate for the missing league coverage. Its current catalogue reports 23,661 ball-by-ball matches, including 3,289 ODIs, 5,954 T20 internationals, and dedicated archives for major T20 leagues such as BBL, BPL, CPL, ILT20, IPL, Nepal Premier League, PSL, SA20, WBBL and WPL. It currently withholds 388 Afghanistan-related matches. The official JSON format is described by Cricsheet as its most complete format; its data is published under the Open Data Commons Attribution License. See:
- https://cricsheet.org/matches/
- https://cricsheet.org/format/
- https://cricsheet.org/licensing/

### Source-selection rule

Use Cricsheet's official JSON archives for International ODI and International T20, plus only the T20 league competitions already represented in Cricket AI Pro's existing feed/archive. Do not ingest every competition in Cricsheet just because it exists there. Preserve the current app's live fixture list and league set. Any existing league without verified historical ball-by-ball coverage must be explicitly marked as limited-coverage; do not pretend its player/phase/venue features are complete. If a league-specific source is later needed, it must be a historical-data-only addition and must not add fixtures or competitions to the app.


## 10. Final checkpoint scenario prediction specification (user-approved)

This is the required next model component. It is a **checkpoint-based scenario probability engine**, not a ball-by-ball live predictor.

### Fixed checkpoints

- T20: 6, 10, 15, and 20 completed overs.
- ODI: 10, 20, 30, 40, and 50 completed overs.
- No prediction is required after every ball or every over. Do not add extra checkpoints.

### First innings: toss-confirmed batting order

After the toss confirms which team bats first, precompute scenario probabilities for that batting/fielding matchup at every applicable checkpoint. Each scenario is conditioned on the score and wickets at that checkpoint (and relevant context such as format, competition, venue, team strengths, toss, and historical scoring/defending patterns).

For example, at T20 six overs the engine must be able to return a probability for multiple plausible score-and-wicket states (e.g. 50/1, 40/2, 32/3), not just one expected score. The numbers are illustrative states, not fixed thresholds. The output is the probability that each team ultimately wins from that first-innings state; the first-innings batting team's score is not itself a win.

At the 20-over T20 / 50-over ODI first-innings checkpoint, use the completed innings total and wickets to estimate the defending team's win probability before the chase begins.

### Second innings: target-conditioned scenarios

At the innings break, once the actual first-innings total and target are known, calculate a new set of scenario probabilities for the chasing team. Condition these on the actual target, overs remaining, wickets lost/remaining, score at each fixed checkpoint, format, competition, teams, venue, and relevant historical chase/defence context.

For example, a 180-run T20 target must have its own six-, ten-, and fifteen-over score/wicket scenario probabilities. Do not reuse generic chase percentages that ignore the actual target. The final 20-over / 50-over checkpoint resolves to the match result when the innings is complete; do not present a speculative future probability after the result is known.



### Team-specific historical trajectory and matchup modelling (additional user requirement)

A checkpoint prediction must not be a generic league-average lookup. The model must estimate what tends to happen **after a given innings state**, conditioned on the exact available context.

For example, if Perth Scorchers are 50/1 after six overs against Melbourne Stars at a particular venue, the engine should use historical innings that are comparable in:
- batting team identity and that team's historical batting/innings progression;
- bowling/opposition team identity and its historical wicket-taking/run-concession profile;
- the specific team-v-team matchup where enough evidence exists;
- venue identity and venue scoring/wicket patterns;
- format and exact competition/season context;
- innings (first innings vs chase), target/required rate when chasing;
- current score, wickets lost, overs completed, and resources remaining;
- confirmed toss/innings order and other verified context.

The engine should estimate a **conditional future trajectory** from each checkpoint: distributions for the next checkpoint's score/wickets and the final innings total (or chase outcome), as well as calibrated match-win probability. This directly answers questions such as whether a side with 50/1 after six overs historically tends to accelerate, maintain pace, or collapse by ten/fifteen/twenty overs against this opponent and at this venue. A low six-over score must not automatically imply a low final total; the model must learn recovery/acceleration patterns from historical comparable innings.

#### Team profiles and sparse-data handling

- Build separate historical profiles for every team/competition combination actually present in the supported historical dataset, with batting, bowling, innings progression, phase, venue, and opponent splits where sample sizes allow.
- Keep men's/women's, international/league, and competition contexts distinct where the data supports reliable identification.
- Use hierarchical shrinkage: team-v-team and team-at-venue estimates are used only when supported by sufficient historical samples; otherwise back off transparently to team-level, competition-level, format-level, and global priors in that order.
- Record sample counts, date ranges, missingness, and confidence for every team/opponent/venue segment. Never fabricate a team's history or claim every matchup has a robust independent model when the sample is small.
- Include opponent bowling strengths and batting-vs-bowling interactions, not only the batting team's own past scores.
- Use recency weighting without discarding older evidence that remains relevant; validate the weighting chronologically.

#### Coverage honesty

"Every team" means every team identifiable in the existing supported competitions and historical archives, not every team in world cricket. Before training, produce a coverage matrix listing each existing supported team and its available seasons, innings, venues, opponents, and delivery/scorecard completeness. Teams or matchups with thin/missing history remain supported through transparent backoff/fallback, not made-up team-specific certainty. Existing competitions without verified historical ball-by-ball coverage remain limited and must retain the current production fallback until reliable historical coverage is established.


### Runtime behaviour and data requirement

- Historical delivery-level archives may be used offline to train and validate the scenario distributions/models.
- **A live ball-by-ball provider is not required.** During a match, the application only needs a reliable scorecard snapshot at the relevant completed-over checkpoint (runs, wickets, overs, and innings/target context).
- At a checkpoint, look up or infer the matching score/wicket scenario and display the two complementary team win probabilities. Do not run or display a prediction on every delivery.
- If a checkpoint scorecard is missing, stale, contradictory, or not yet complete, do not guess; keep the prior checkpoint or mark the scenario unavailable until reliable data arrives.
- Fancy/over-based sections should align with these exact checkpoint overs. This alignment is a product requirement; it is not a claim that the model predicts or guarantees a Fancy-market outcome.

### Training, calibration, and safeguards

- Train on historical innings states from the in-scope competitions only: International ODI, International T20, and T20 leagues already supported by the application. Do not introduce matches, teams, leagues, formats, or providers.
- Use match-grouped chronological splits so innings/states from the same match cannot leak across train/calibration/test partitions.
- Evaluate probability quality (log loss, Brier score, calibration) by checkpoint, format, competition, innings, target band, and data coverage. Compare with simple score/required-rate baselines.
- Prevent impossible states (overs beyond innings length, wickets beyond the legal limit, scores inconsistent with innings rules) and test tie/super-over, rain-shortened/DLS, abandoned, and incomplete-match handling. If a special case is not validated, abstain or retain the existing production prediction rather than fabricate a probability.
- Keep this engine isolated from the existing pre-match candidate and production model until it passes offline evaluation and the user separately approves integration. No production artifact, inference path, fixture feed, scheduler, website, or Apps Script changes are authorized by this specification.

### Explicitly not part of this requirement

- Ball-by-ball prediction or delivery-by-delivery live event ingestion.
- Automatic predictions at every over.
- New live data providers or fixture/competition additions.
- Replacing the existing pre-match model merely because the scenario engine has been specified.

## 11. Side-by-side model and Elo comparison (user-approved)

The existing production model must remain active and visible. The new research models are additional comparison candidates, not replacements. No model is promoted, hidden, or substituted automatically.

For each eligible match, display/report these as separate, clearly labelled outputs:

1. **Existing production model** — its current match-winning probability, unchanged.
2. **Elo rating** — each team's current format/competition-aware Elo points, plus the Elo-implied win probability. Elo points are a team-strength rating; the implied probability is a separate quantity.
3. **New AI scenario model** — its calibrated win probability at the applicable fixed checkpoint, with the batting/innings state and target context shown.
4. **Model performance** — historical out-of-time accuracy, log loss, Brier score, calibration, and evaluation sample count for each model/route. Report by format, competition, innings, and checkpoint where sample size permits.

Never label a 65% match-win probability as a model accuracy score. Match-specific probability and historical model performance must remain visually and statistically distinct.

The offline research report must compare the frozen existing-production prediction (where historical predictions or reproducible artifacts permit a faithful replay), Elo-implied probability, and the new scenario model on the same eligible match/state cohort and prediction cutoff. If the original production model cannot be faithfully replayed for a historical cohort, state that limitation and do not present a retrained proxy as the actual production model.

For the first innings, Elo is a team-strength prior/context signal; the scenario engine's checkpoint probability must still respond to score, wickets, innings, opponent, venue, competition, and toss. For the chase, the scenario probability must additionally condition on the actual target and current chase state.

Keep all three views side-by-side in research outputs first. Any later application/UI presentation or production inference integration requires a separate explicit approval. The current production model, artifacts, and inference route remain untouched.
