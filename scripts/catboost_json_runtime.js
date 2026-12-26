/* Numerical-only CatBoost JSON inference for the APK browser runtime. */
(function (root) {
  'use strict';
  function sigmoid(value) {
    if (value >= 0) return 1 / (1 + Math.exp(-value));
    const exp = Math.exp(value); return exp / (1 + exp);
  }
  function validate(model) {
    if (!model || !Array.isArray(model.oblivious_trees) || !model.features_info) throw new TypeError('Invalid CatBoost JSON model');
    const info = model.features_info;
    if ((info.categorical_features || []).length || (info.ctrs || []).length) throw new Error('Browser runtime accepts numerical-only CatBoost models');
    for (const tree of model.oblivious_trees) for (const split of (tree.splits || [])) {
      if (split.split_type !== 'FloatFeature' || !Number.isInteger(split.float_feature_index)) throw new Error('Unsupported CatBoost split; numerical FloatFeature required');
    }
  }
  function predictRaw(model, featureValues) {
    validate(model);
    if (!Array.isArray(featureValues)) throw new TypeError('Feature values must be an array');
    let sum = 0;
    for (const tree of model.oblivious_trees) {
      const splits = tree.splits || []; let leafIndex = 0;
      for (let i = 0; i < splits.length; i += 1) {
        const split = splits[i];
        const floatMeta = model.features_info?.float_features?.[split.float_feature_index];
        const flatIndex = Number.isInteger(floatMeta?.flat_feature_index)
          ? floatMeta.flat_feature_index
          : Number.isInteger(floatMeta?.feature_index)
            ? floatMeta.feature_index
            : split.float_feature_index;
        const value = Math.fround(Number(featureValues[flatIndex]));
        if (Number.isFinite(value) && value > Number(split.border)) leafIndex |= 1 << i;
      }
      const leaf = tree.leaf_values && tree.leaf_values[leafIndex];
      if (!Number.isFinite(Number(leaf))) throw new Error('CatBoost leaf value is missing');
      sum += Number(leaf);
    }
    const sb = model.scale_and_bias || [1, [0]];
    return sum * Number(sb[0] ?? 1) + Number((sb[1] || [0])[0] ?? 0);
  }
  function predictProbability(model, values) { return sigmoid(predictRaw(model, values)); }
  function key(parts) { return parts.map(v => v == null || v === '' ? '__UNKNOWN__' : String(v)).join('|'); }
  function chooseProfile(profiles, group, exactKey, compKey, formatKey) {
    const exact = profiles?.[group]?.[exactKey];
    if (exact && Number(exact.sample_matches || 0) >= 8) return { ...exact, _profile_source: 'team/opponent/venue' };
    const comp = profiles?.competition?.[compKey];
    if (comp && Number(comp.sample_matches || 0) >= 8) return { ...comp, _profile_source: 'competition' };
    const format = profiles?.format?.[formatKey];
    if (format && Number(format.sample_matches || 0) >= 8) return { ...format, _profile_source: 'format' };
    return {};
  }
  function normalizeVenueName(value, grounds) {
    const raw = String(value || '').trim().replace(/\s+/g, ' ');
    if (!raw) return '';
    const normalize = text => String(text || '').normalize('NFKD').toLowerCase()
      .replace(/[\u0300-\u036f]/g, '').replace(/&/g, ' and ')
      .replace(/[^a-z0-9]+/g, ' ').trim().replace(/\s+/g, ' ');
    const target = normalize(raw);
    const matches = [];
    for (const ground of Array.isArray(grounds) ? grounds : []) {
      const canonical = String(ground?.name || '').trim();
      if (!canonical) continue;
      const labels = [canonical, ...(Array.isArray(ground.aliases) ? ground.aliases : [])];
      const matched = labels.some(label => {
        const alias = normalize(label);
        return alias && (target === alias || target.startsWith(alias + ' ') || target.endsWith(' ' + alias));
      });
      if (matched) matches.push(canonical);
    }
    const unique = [...new Set(matches)];
    // Never guess when an alias is ambiguous; preserve the provider's label.
    return unique.length === 1 ? unique[0] : raw;
  }

  function chooseVenueMatchupScenario(profiles, state) {
    const fmt = String(state.fmt || state.format || '');
    const gender = String(state.gender || 'male');
    const competition = String(state.competition || '');
    const venue = String(state.venue || '');
    const batting = String(state.batting_team || '');
    const bowling = String(state.bowling_team || '');
    const innings = String(Number(state.innings || 1));
    const checkpoint = String(Number(state.checkpoint || 0));
    const scenarios = profiles?.venue_batting_bowling_scenarios || {};
    const candidates = [
      ['exact:' + key([fmt, gender, competition, venue, batting, bowling, innings, checkpoint]), 'exact_competition_venue_batting_bowling'],
      ['cross_competition:' + key([fmt, gender, venue, batting, bowling, innings, checkpoint]), 'venue_batting_bowling_across_competitions'],
      ['venue_batting_team:' + key([fmt, gender, venue, batting, innings, checkpoint]), 'venue_and_batting_team'],
      ['venue_bowling_team:' + key([fmt, gender, venue, bowling, innings, checkpoint]), 'venue_and_bowling_team'],
      // Preserve the known ground context before falling back to cross-venue team history.
      ['venue:' + key([fmt, gender, venue, innings, checkpoint]), 'venue_across_teams'],
      ['team_matchup:' + key([fmt, gender, batting, bowling, innings, checkpoint]), 'team_matchup_across_venues'],
      ['batting_team:' + key([fmt, gender, batting, innings, checkpoint]), 'batting_team_across_venues'],
      ['bowling_team:' + key([fmt, gender, bowling, innings, checkpoint]), 'bowling_team_across_venues'],
      ['competition:' + key([fmt, gender, competition, innings, checkpoint]), 'competition_baseline'],
      ['format:' + key([fmt, gender, innings, checkpoint]), 'format_baseline']
    ];
    for (const [profileKey, source] of candidates) {
      const profile = scenarios[profileKey];
      if (!profile || Number(profile.sample_matches || 0) < 3) continue;
      const hasMetric = Number(state.innings || 1) === 2
        ? Number.isFinite(Number(profile.target_ratio_q50))
        : Number.isFinite(Number(profile.score_q50));
      if (hasMetric) return { ...profile, _profile_source: source };
    }
    return { sample_matches: 0, _profile_source: 'model_only_no_matching_history' };
  }
  function checkpointFeatureVector(bundle, state) {
    if (!bundle || bundle.model_type !== 'checkpoint_scenario_browser_numeric_v1') throw new Error('Browser checkpoint model is unavailable or has an unsupported version');
    const features = bundle.features || {}, profiles = bundle.inference_profiles || {};
    const fmt = String(state.fmt || state.format || ''), gender = String(state.gender || 'male');
    const competition = String(state.competition || ''), battingTeam = String(state.batting_team || '');
    const bowlingTeam = String(state.bowling_team || ''), venue = String(state.venue || '');
    const base = [fmt, gender, competition], compKey = key(base), formatKey = key([fmt, gender]);
    const batting = chooseProfile(profiles, 'batting', key([...base, battingTeam]), compKey, formatKey);
    const bowling = chooseProfile(profiles, 'bowling', key([...base, bowlingTeam]), compKey, formatKey);
    const venueProfile = chooseProfile(profiles, 'venue', key([...base, venue]), compKey, formatKey);
    const matchup = chooseProfile(profiles, 'matchup', key([...base, battingTeam, bowlingTeam]), compKey, formatKey);
    const scenario = chooseVenueMatchupScenario(profiles, state);
    const fallback = profiles.competition?.[compKey] || profiles.format?.[formatKey] || {};
    const checkpoint = Number(state.checkpoint), innings = Number(state.innings);
    const runs = Number(state.runs), wickets = Number(state.wickets);
    const inningsLength = fmt === 'ODI' ? 50 : 20;
    const oversRemaining = Math.max(0, inningsLength - checkpoint);
    const targetCheckpoint = Number(state.target_checkpoint ?? checkpoint);
    const target = innings === 2 && Number(state.target) > 0 ? Number(state.target) : 0;
    const runsRequired = innings === 2 && target > 0 ? Math.max(0, target - runs) : 0;
    const requiredRate = innings === 2 && target > 0 && oversRemaining > 0 ? runsRequired / oversRemaining : 0;
    const numeric = {
      innings, checkpoint, runs, wickets, run_rate: checkpoint > 0 ? runs / checkpoint : 0,
      overs_remaining: oversRemaining, target_checkpoint: targetCheckpoint, target, runs_required: runsRequired, required_rate: requiredRate,
      toss_winner_batting: state.toss_winner && battingTeam.toLowerCase() === String(state.toss_winner).toLowerCase() ? 1 : 0
    };
    for (const source of [fallback, batting, bowling, venueProfile, matchup]) {
      for (const [name, value] of Object.entries(source || {})) if (name !== 'sample_matches' && Number.isFinite(Number(value))) numeric[name] = Number(value);
    }
    if (batting.batting_elo == null) numeric.batting_elo = 1500;
    if (bowling.bowling_elo == null) numeric.bowling_elo = 1500;
    const vector = new Array(Number(features.count || 0)).fill(0);
    const categorical = {
      format: fmt, gender, competition, venue, batting_team: battingTeam, bowling_team: bowlingTeam,
      season: String(state.season || new Date().getUTCFullYear()), toss_decision: String(state.toss_decision || '__UNKNOWN__'),
      venue_competition: [fmt, gender, competition, venue].join('|'),
      venue_batting_team: [fmt, gender, venue, battingTeam].join('|'),
      venue_bowling_team: [fmt, gender, venue, bowlingTeam].join('|'),
      venue_matchup: [fmt, gender, venue, battingTeam, bowlingTeam].join('|')
    };
    for (const [name, value] of Object.entries(categorical)) {
      const map = features.categorical_indices?.[name] || {}, index = map[value] ?? map.__UNKNOWN__;
      if (Number.isInteger(index)) vector[index] = 1;
    }
    for (const [name, index] of Object.entries(features.numeric_indices || {})) {
      const value = numeric[name]; vector[index] = Number.isFinite(Number(value)) ? Number(value) : -1;
    }
    return { vector, numeric, categorical, history: { batting, bowling, venue: venueProfile, matchup, scenario } };
  }
  function predictCheckpoint(bundle, state) {
    const built = checkpointFeatureVector(bundle, state), raw = predictProbability(bundle.model, built.vector);
    const calibration = bundle.calibrator, clipped = Math.max(1e-6, Math.min(1 - 1e-6, raw));
    const calibrated = calibration ? sigmoid(Number(calibration.coefficient) * Math.log(clipped / (1 - clipped)) + Number(calibration.intercept)) : raw;
    const battingElo = Number(built.numeric.batting_elo ?? 1500), bowlingElo = Number(built.numeric.bowling_elo ?? 1500);
    const elo = 1 / (1 + Math.pow(10, Math.max(-8, Math.min(8, (bowlingElo - battingElo) / 400))));
    return { batting_team_probability: calibrated * 100, bowling_team_probability: (1 - calibrated) * 100,
      elo_batting_probability: elo * 100, batting_elo_points: battingElo, bowling_elo_points: bowlingElo, feature_vector: built.vector, history: built.history };
  }
  function predictInningsScore(bundle, state) {
    if (!bundle || bundle.model_type !== 'checkpoint_scenario_browser_numeric_v1') throw new Error('Browser checkpoint model is unavailable or has an unsupported version');
    const requestedFormat = String(state.fmt || state.format || '');
    const requestedTargetCheckpoint = state.target_checkpoint == null ? 20 : Number(state.target_checkpoint);
    // Use one shared, gender-aware projection head for every T20I and T20 league.
    // Keep only the separately validated Hundred checkpoint heads format-specific.
    const projection = requestedFormat === 'THE_HUNDRED' && requestedTargetCheckpoint >= 20 && bundle.hundred_final_score_projection
      ? bundle.hundred_final_score_projection
      : requestedFormat === 'THE_HUNDRED' && bundle.hundred_innings_score_projection
        ? bundle.hundred_innings_score_projection
        : bundle.innings_score_projection;
    if (!projection || !projection.model || !projection.features) throw new Error('Automatic innings score projection model is not included in this browser bundle');
    if (state.target_checkpoint == null) {
      // Backward-compatible pre-match projection for older callers. Live forecast
      // callers must supply target_checkpoint and use the state-aware bundle below.
      const legacyInnings = Number(state.innings || 1);
      const legacyTarget = legacyInnings === 2 ? Number(state.target || 0) : 0;
      if (legacyInnings === 2 && (!Number.isInteger(legacyTarget) || legacyTarget < 1)) throw new Error('A valid first-innings target is required for the second-innings forecast');
      const legacyBuilt = checkpointFeatureVector(bundle, { ...state, innings: legacyInnings, runs: 0, wickets: 0, target: legacyTarget });
      const legacyFeatures = projection.features, legacyVector = new Array(Number(legacyFeatures.count || 0)).fill(0);
      for (const [name, value] of Object.entries(legacyBuilt.categorical || {})) {
        const map = legacyFeatures.categorical_indices?.[name] || {}, index = map[value] ?? map.__UNKNOWN__;
        if (Number.isInteger(index)) legacyVector[index] = 1;
      }
      for (const [name, index] of Object.entries(legacyFeatures.numeric_indices || {})) {
        const value = legacyBuilt.numeric[name]; legacyVector[index] = Number.isFinite(Number(value)) ? Number(value) : -1;
      }
      const modelRuns = Math.max(0, predictRaw(projection.model, legacyVector));
      const scenario = legacyBuilt.history?.scenario || {}, samples = Number(scenario.sample_matches || 0);
      let scenarioRuns = null;
      if (legacyInnings === 1 && Number.isFinite(Number(scenario.score_q50))) scenarioRuns = Number(scenario.score_q50);
      else if (legacyInnings === 2 && legacyTarget > 0 && Number.isFinite(Number(scenario.target_ratio_q50))) scenarioRuns = Number(scenario.target_ratio_q50) * legacyTarget;
      // Historical scenario profiles are descriptive context only. Holdout validation
      // showed blending them into the score forecast worsens MAE, so keep the
      // state-aware model forecast authoritative until a separately validated
      // calibration policy is available.
      const weight = 0;
      const predicted = modelRuns;
      return { predicted_runs: predicted, model_predicted_runs: modelRuns,
        scenario_historical_median: scenarioRuns, scenario_sample_matches: samples,
        scenario_source: scenario._profile_source || 'model_only_sparse_scenario',
        scenario_weight: weight, feature_vector: legacyVector, history: legacyBuilt.history,
        innings: legacyInnings, target: legacyTarget };
    }
    if (projection.features.numeric_indices?.runs == null || projection.features.numeric_indices?.wickets == null ||
        projection.features.numeric_indices?.target_checkpoint == null) throw new Error('State-aware score projection model has not been published yet; refusing to show a pre-match-only forecast as live');
    const innings = Number(state.innings || 1);
    if (![1, 2].includes(innings)) throw new Error('Innings score projection supports innings one or two');
    const target = innings === 2 ? Number(state.target || 0) : 0;
    if (innings === 2 && (!Number.isInteger(target) || target < 1)) throw new Error('A valid first-innings target is required for the second-innings forecast');
    const currentCheckpoint = Math.max(0, Number(state.checkpoint || 0));
    const targetCheckpoint = Math.max(currentCheckpoint, Number(state.target_checkpoint ?? currentCheckpoint));
    const currentRuns = Math.max(0, Number(state.runs || 0));
    const built = checkpointFeatureVector(bundle, { ...state, innings, checkpoint: currentCheckpoint,
      target_checkpoint: targetCheckpoint, runs: currentRuns, wickets: Number(state.wickets || 0), target });
    const features = projection.features, vector = new Array(Number(features.count || 0)).fill(0);
    for (const [name, value] of Object.entries(built.categorical || {})) {
      const map = features.categorical_indices?.[name] || {}, index = map[value] ?? map.__UNKNOWN__;
      if (Number.isInteger(index)) vector[index] = 1;
    }
    for (const [name, index] of Object.entries(features.numeric_indices || {})) {
      const value = built.numeric[name]; vector[index] = Number.isFinite(Number(value)) ? Number(value) : -1;
    }
    const modelRemainingRuns = Math.max(0, predictRaw(projection.model, vector));
    const scenario = chooseVenueMatchupScenario(bundle.inference_profiles || {}, {
      ...state, innings, checkpoint: targetCheckpoint, target
    }) || {};
    const scenarioSamples = Number(scenario.sample_matches || 0);
    let scenarioRemainingRuns = null;
    let scenarioTotalRuns = null;
    if (innings === 1 && Number.isFinite(Number(scenario.score_q50))) {
      scenarioTotalRuns = Number(scenario.score_q50);
    } else if (innings === 2 && target > 0 && Number.isFinite(Number(scenario.target_ratio_q50))) {
      scenarioTotalRuns = Number(scenario.target_ratio_q50) * target;
    }
    if (scenarioTotalRuns != null) scenarioRemainingRuns = Math.max(0, scenarioTotalRuns - currentRuns);
    // Keep historical ground/team scenarios available as context, but do not
    // blend them into the live forecast: chronological holdout tests showed
    // that scenario blending regresses the model-only MAE at every tested
    // minimum-sample threshold.
    const scenarioWeight = 0;
    const remainingRuns = modelRemainingRuns;
    let predictedRuns = currentRuns + remainingRuns;
    if (innings === 2 && target > 0) predictedRuns = Math.min(target, predictedRuns);
    return { predicted_runs: predictedRuns, predicted_remaining_runs: remainingRuns,
      model_predicted_remaining_runs: modelRemainingRuns, scenario_historical_total: scenarioTotalRuns,
      scenario_sample_matches: scenarioSamples, scenario_source: scenario._profile_source || 'model_only_sparse_scenario',
      scenario_weight: scenarioWeight, feature_vector: vector, history: built.history,
      innings, target, current_checkpoint: currentCheckpoint, target_checkpoint: targetCheckpoint };
  }
  function predictFirstInningsScore(bundle, state) {
    return predictInningsScore(bundle, { ...state, innings: 1, target: 0 });
  }
  const api = { validate, predictRaw, predictProbability, sigmoid, checkpointFeatureVector, predictCheckpoint, predictFirstInningsScore, predictInningsScore, chooseVenueMatchupScenario, normalizeVenueName };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (root) root.CatBoostJsonRuntime = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
