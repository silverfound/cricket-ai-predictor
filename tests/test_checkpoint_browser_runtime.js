const assert = require('node:assert/strict');
const runtime = require('../scripts/catboost_json_runtime.js');
const groundRegistry = [
  { name: 'Junction Oval', aliases: ['St Kilda Cricket Ground'] },
  { name: 'Melbourne Cricket Ground', aliases: ['MCG'] },
  { name: 'The Gabba', aliases: ['Brisbane Cricket Ground'] }
];
assert.equal(runtime.normalizeVenueName('Junction Oval', groundRegistry), 'Junction Oval');
assert.equal(runtime.normalizeVenueName('Junction Oval, Melbourne', groundRegistry), 'Junction Oval');
assert.equal(runtime.normalizeVenueName('St Kilda Cricket Ground, Melbourne', groundRegistry), 'Junction Oval');
assert.equal(runtime.normalizeVenueName('MCG, Melbourne', groundRegistry), 'Melbourne Cricket Ground');
assert.equal(runtime.normalizeVenueName('Brisbane Cricket Ground', groundRegistry), 'The Gabba');
assert.equal(runtime.normalizeVenueName('New City Cricket Ground', groundRegistry), 'New City Cricket Ground');
assert.equal(runtime.normalizeVenueName('Shared Oval', [
  { name: 'Ground A', aliases: ['Shared Oval'] },
  { name: 'Ground B', aliases: ['Shared Oval'] }
]), 'Shared Oval');

const bundle = {
  model_type: 'checkpoint_scenario_browser_numeric_v1',
  features: { count: 2, categorical_indices: { format: { ODI: 0 } }, numeric_indices: { checkpoint: 1 } },
  model: { features_info: { float_features: [{feature_index:0},{feature_index:1}] }, scale_and_bias: [1,[0]],
    oblivious_trees: [{ splits: [{split_type:'FloatFeature',float_feature_index:1,border:20}], leaf_values: [-0.5,0.5] }] },
  calibrator: { coefficient: 1.1, intercept: 0.1 },
  inference_profiles: { batting:{}, bowling:{}, venue:{}, matchup:{}, competition:{}, format:{},
    venue_batting_bowling_scenarios: {
      'exact:ODI|male|International ODI|Ground|A|B|1|30': {
        sample_matches: 20, score_q20: 170, score_q50: 200, score_q80: 225
      },
      'exact:ODI|male|International ODI|Ground|A|C|1|30': {
        sample_matches: 8, score_q20: 140, score_q50: 150, score_q80: 165
      },
      'team_matchup:ODI|male|A|D|1|30': {
        sample_matches: 12, score_q20: 160, score_q50: 175, score_q80: 190
      },
      'bowling_team:ODI|male|D|1|30': {
        sample_matches: 25, score_q20: 155, score_q50: 168, score_q80: 185
      },
      'exact:ODI|male|International ODI|Ground|B|A|2|30': {
        sample_matches: 9, score_q20: 120, score_q50: 145, score_q80: 170,
        target_ratio_q20: 0.72, target_ratio_q50: 0.86, target_ratio_q80: 0.98
      }
    }
  }
};
const state = { fmt:'ODI', gender:'male', competition:'International ODI', venue:'Ground', batting_team:'A',
  bowling_team:'B', season:2026, toss_decision:'bat', toss_winner:'A', innings:1, checkpoint:30, runs:180, wickets:4 };
const built = runtime.checkpointFeatureVector(bundle, state);
assert.equal(built.vector[0], 1); assert.equal(built.vector[1], 30);
assert.equal(built.numeric.run_rate, 6); assert.equal(built.numeric.overs_remaining, 20);
assert.equal(built.numeric.target, 0);
assert.equal(built.numeric.runs_required, 0);
assert.equal(built.numeric.required_rate, 0);
const prediction = runtime.predictCheckpoint(bundle, state);
assert.ok(prediction.batting_team_probability > 50);
assert.ok(Math.abs(prediction.batting_team_probability + prediction.bowling_team_probability - 100) < 1e-9);
const projectionBundle = {...bundle, innings_score_projection: {
  features: { count: 2, categorical_indices: { format: { ODI: 0 } }, numeric_indices: { checkpoint: 1 } },
  model: { features_info: { float_features: [{feature_index:0},{feature_index:1}] }, scale_and_bias: [1,[0]],
    oblivious_trees: [{ splits: [{split_type:'FloatFeature',float_feature_index:1,border:20}], leaf_values: [150,180] }] }
}};
const firstInningsForecast = runtime.predictFirstInningsScore(projectionBundle, state);
assert.equal(firstInningsForecast.model_predicted_runs, 180);
assert.equal(firstInningsForecast.scenario_historical_median, 200);
assert.equal(firstInningsForecast.scenario_sample_matches, 20);
assert.equal(firstInningsForecast.scenario_source, 'exact_competition_venue_batting_bowling');
assert.equal(firstInningsForecast.scenario_weight, 0);
assert.equal(firstInningsForecast.predicted_runs, 180);
assert.equal(firstInningsForecast.feature_vector[1], 30);
const otherOpponent = runtime.predictInningsScore(projectionBundle, {...state, bowling_team:'C'});
assert.equal(otherOpponent.scenario_historical_median, 150);
assert.equal(otherOpponent.predicted_runs, 180);
const secondInningsForecast = runtime.predictInningsScore(projectionBundle, {...state, innings: 2, target: 185, batting_team:'B', bowling_team:'A'});
assert.equal(secondInningsForecast.innings, 2);
assert.equal(secondInningsForecast.target, 185);
assert.equal(secondInningsForecast.scenario_source, 'exact_competition_venue_batting_bowling');
assert.equal(secondInningsForecast.scenario_sample_matches, 9);
assert.equal(secondInningsForecast.scenario_historical_median, 159.1);
assert.equal(secondInningsForecast.scenario_weight, 0); assert.equal(secondInningsForecast.predicted_runs, 180);
// Matrix checks: hold teams constant and change only ground; then hold ground constant and change both teams.
const scenarioMatrixBundle = {...projectionBundle, inference_profiles: {
  ...projectionBundle.inference_profiles,
  venue_batting_bowling_scenarios: {
    ...projectionBundle.inference_profiles.venue_batting_bowling_scenarios,
    'exact:ODI|male|International ODI|Ground B|A|B|1|30': {
      sample_matches: 11, score_q20: 145, score_q50: 165, score_q80: 185
    },
    'exact:ODI|male|International ODI|Ground|X|Y|1|30': {
      sample_matches: 7, score_q20: 130, score_q50: 150, score_q80: 175
    }
  }
}};
const sameTeamsOtherGround = runtime.predictInningsScore(
  scenarioMatrixBundle, {...state, venue:'Ground B'}
);
assert.equal(sameTeamsOtherGround.scenario_source, 'exact_competition_venue_batting_bowling');
assert.equal(sameTeamsOtherGround.scenario_historical_median, 165);
assert.equal(sameTeamsOtherGround.scenario_sample_matches, 11);
const otherTeamsSameGround = runtime.predictInningsScore(
  scenarioMatrixBundle, {...state, venue:'Ground', batting_team:'X', bowling_team:'Y'}
);
assert.equal(otherTeamsSameGround.scenario_source, 'exact_competition_venue_batting_bowling');
assert.equal(otherTeamsSameGround.scenario_historical_median, 150);
assert.equal(otherTeamsSameGround.scenario_sample_matches, 7);
const newGroundFallback = runtime.predictInningsScore(projectionBundle, {...state, venue:'New Ground', bowling_team:'D'});
assert.equal(newGroundFallback.scenario_source, 'team_matchup_across_venues');
assert.equal(newGroundFallback.scenario_sample_matches, 12);
const debutTeamFallback = runtime.predictInningsScore(projectionBundle, {...state, venue:'New Ground', batting_team:'Debut Team', bowling_team:'D'});
assert.equal(debutTeamFallback.scenario_source, 'bowling_team_across_venues');
assert.equal(debutTeamFallback.scenario_sample_matches, 25);
const groundFirstBundle = {...projectionBundle, inference_profiles: {
  ...projectionBundle.inference_profiles,
  venue_batting_bowling_scenarios: {
    ...projectionBundle.inference_profiles.venue_batting_bowling_scenarios,
    'venue:ODI|male|Ground|1|30': { sample_matches: 5, score_q20: 180, score_q50: 190, score_q80: 205 }
  }
}};
const groundHistoryBeatsCrossVenueMatchup = runtime.predictInningsScore(
  groundFirstBundle, {...state, bowling_team:'D'}
);
assert.equal(groundHistoryBeatsCrossVenueMatchup.scenario_source, 'venue_across_teams');
assert.equal(groundHistoryBeatsCrossVenueMatchup.scenario_sample_matches, 5);
const groundFeatureBundle = {
  model_type: 'checkpoint_scenario_browser_numeric_v1',
  features: { count: 2, categorical_indices: { venue: { 'Ground A': 0, 'Ground B': 1 } }, numeric_indices: {} },
  inference_profiles: { batting:{}, bowling:{}, venue:{}, matchup:{}, competition:{}, format:{}, venue_batting_bowling_scenarios:{} },
  innings_score_projection: {
    features: { count: 2, categorical_indices: { venue: { 'Ground A': 0, 'Ground B': 1 } }, numeric_indices: {} },
    model: { features_info: { float_features: [{feature_index:0},{feature_index:1}] }, scale_and_bias: [1,[0]],
      oblivious_trees: [{ splits: [{split_type:'FloatFeature',float_feature_index:1,border:0.5}], leaf_values: [100,150] }] }
  }
};
const groundAProjection = runtime.predictInningsScore(groundFeatureBundle, {...state, venue:'Ground A'});
const groundBProjection = runtime.predictInningsScore(groundFeatureBundle, {...state, venue:'Ground B'});
assert.equal(groundAProjection.feature_vector[0], 1);
assert.equal(groundAProjection.feature_vector[1], 0);
assert.equal(groundBProjection.feature_vector[0], 0);
assert.equal(groundBProjection.feature_vector[1], 1);
assert.equal(groundAProjection.model_predicted_runs, 100);
assert.equal(groundBProjection.model_predicted_runs, 150);
const dynamicProjectionBundle = {
  ...bundle,
  innings_score_projection: {
    features: { count: 3, categorical_indices: {}, numeric_indices: { runs: 0, wickets: 1, target_checkpoint: 2 } },
    model: { features_info: { float_features: [{feature_index:0},{feature_index:1},{feature_index:2}] },
      scale_and_bias: [1,[0]],
      oblivious_trees: [{ splits: [{split_type:'FloatFeature',float_feature_index:1,border:3}],
        leaf_values: [30,10] }] }
  }
};
const dynamicBase = {...state, checkpoint:6, runs:70, target_checkpoint:10};
const dynamicOneWicket = runtime.predictInningsScore(dynamicProjectionBundle, {...dynamicBase, wickets:1});
const dynamicFiveWickets = runtime.predictInningsScore(dynamicProjectionBundle, {...dynamicBase, wickets:5});
assert.equal(dynamicOneWicket.feature_vector[0], 70);
assert.equal(dynamicOneWicket.feature_vector[1], 1);
assert.equal(dynamicOneWicket.feature_vector[2], 10);
assert.equal(dynamicOneWicket.predicted_remaining_runs, 30);
assert.equal(dynamicOneWicket.predicted_runs, 100);
assert.equal(dynamicFiveWickets.predicted_remaining_runs, 10);
assert.equal(dynamicFiveWickets.predicted_runs, 80);
assert.throws(() => runtime.predictInningsScore(projectionBundle, {...dynamicBase, wickets:1}),
  /State-aware score projection model has not been published yet/);
const noHistoryFallback = runtime.predictInningsScore(projectionBundle, {...state, venue:'Unknown Ground', batting_team:'New Team', bowling_team:'New Opponent'});
assert.equal(noHistoryFallback.scenario_source, 'model_only_no_matching_history');
assert.ok(Number.isFinite(noHistoryFallback.predicted_runs));
assert.throws(() => runtime.predictInningsScore(projectionBundle, {...state, innings: 2, target: 0}), /target is required/);
assert.throws(() => runtime.predictFirstInningsScore(bundle, state), /not included/);
assert.throws(() => runtime.predictCheckpoint({...bundle, model_type:'bad'}, state), /unsupported version/);
const hundredProjectionBundle = {
  ...bundle,
  innings_score_projection: {
    features: { count: 3, categorical_indices: {}, numeric_indices: { runs: 0, wickets: 1, target_checkpoint: 2 } },
    model: { features_info: { float_features: [{feature_index:0},{feature_index:1},{feature_index:2}] }, scale_and_bias: [1,[0]],
      oblivious_trees: [{ splits: [{split_type:'FloatFeature',float_feature_index:0,border:50}], leaf_values: [5,10] }] }
  },
  hundred_innings_score_projection: {
    component_type: 'checkpoint_state_to_future_checkpoint_projection',
    features: { count: 3, categorical_indices: {}, numeric_indices: { runs: 0, wickets: 1, target_checkpoint: 2 } },
    model: { features_info: { float_features: [{feature_index:0},{feature_index:1},{feature_index:2}] }, scale_and_bias: [1,[0]],
      oblivious_trees: [{ splits: [{split_type:'FloatFeature',float_feature_index:0,border:50}], leaf_values: [20,30] }] }
  }
};
const hundredState = { fmt:'THE_HUNDRED', gender:'male', competition:'The Hundred', venue:"Lord's Cricket Ground",
  batting_team:'London Spirit', bowling_team:'Oval Invincibles', season:2026, toss_decision:'bat',
  innings:1, checkpoint:10, target_checkpoint:20, runs:70, wickets:2 };
const hundredForecast = runtime.predictInningsScore(hundredProjectionBundle, hundredState);
assert.equal(hundredForecast.predicted_remaining_runs, 30);
assert.equal(hundredForecast.predicted_runs, 100);
assert.equal(hundredForecast.feature_vector[0], 70);
const nonHundredForecast = runtime.predictInningsScore(hundredProjectionBundle, {...hundredState, fmt:'T20I', format:'T20I'});
assert.equal(nonHundredForecast.predicted_remaining_runs, 10);
assert.equal(nonHundredForecast.predicted_runs, 80);
const hundredFinalScoreBundle = {
  ...hundredProjectionBundle,
  hundred_final_score_projection: {
    component_type: 'hundred_final_score_projection',
    features: { count: 3, categorical_indices: {}, numeric_indices: { runs: 0, wickets: 1, target_checkpoint: 2 } },
    model: { features_info: { float_features: [{feature_index:0,flat_feature_index:0}] }, scale_and_bias: [1,[0]],
      oblivious_trees: [{ splits: [{split_type:'FloatFeature',float_feature_index:0,border:50}], leaf_values: [40,50] }] }
  }
};
const hundredFinalForecast = runtime.predictInningsScore(hundredFinalScoreBundle, hundredState);
assert.equal(hundredFinalForecast.predicted_remaining_runs, 50);
assert.equal(hundredFinalForecast.predicted_runs, 120);
const hundredIntermediateForecast = runtime.predictInningsScore(hundredFinalScoreBundle, {...hundredState, target_checkpoint:15});
assert.equal(hundredIntermediateForecast.predicted_remaining_runs, 30);
assert.equal(hundredIntermediateForecast.predicted_runs, 100);
const float32HundredBundle = {
  ...hundredProjectionBundle,
  hundred_final_score_projection: {
    component_type: 'hundred_final_score_projection',
    features: { count: 3, categorical_indices: {}, numeric_indices: { runs: 0, wickets: 1, target_checkpoint: 2 } },
    model: { features_info: { float_features: [{feature_index:0,flat_feature_index:0}] }, scale_and_bias: [1,[0]],
      oblivious_trees: [{ splits: [{split_type:'FloatFeature',float_feature_index:0,border:0.1}], leaf_values: [5,10] }] }
  }
};
const float32HundredForecast = runtime.predictInningsScore(float32HundredBundle, {...hundredState, runs:0.1});
assert.equal(float32HundredForecast.predicted_remaining_runs, 10);
assert.equal(float32HundredForecast.predicted_runs, 10.1);
const compactHundredProjectionBundle = {
  ...hundredProjectionBundle,
  hundred_innings_score_projection: {
    component_type: 'checkpoint_state_to_future_checkpoint_projection',
    features: { count: 6, categorical_indices: {}, numeric_indices: { target_checkpoint: 1, runs: 2, wickets: 5 } },
    model: { features_info: { float_features: [{feature_index:0,flat_feature_index:2}] }, scale_and_bias: [1,[0]],
      oblivious_trees: [{ splits: [{split_type:'FloatFeature',float_feature_index:0,border:50}], leaf_values: [5,10] }] }
  }
};
const compactHundredForecast = runtime.predictInningsScore(compactHundredProjectionBundle, hundredState);
assert.equal(compactHundredForecast.feature_vector[2], 70);
assert.equal(compactHundredForecast.predicted_remaining_runs, 10);
assert.equal(compactHundredForecast.predicted_runs, 80);
const femaleT20IHeadBundle = {
  ...dynamicProjectionBundle,
  female_t20i_innings_score_projection: {
    component_type: 'female_t20i_checkpoint_projection',
    features: { count: 3, categorical_indices: {}, numeric_indices: { runs: 0, wickets: 1, target_checkpoint: 2 } },
    model: { features_info: { float_features: [{feature_index:0},{feature_index:1},{feature_index:2}] }, scale_and_bias: [1,[0]],
      oblivious_trees: [{ splits: [{split_type:'FloatFeature',float_feature_index:0,border:50}], leaf_values: [40,60] }] }
  }
};
const femaleT20IState = { ...dynamicBase, fmt:'T20I', format:'T20I', gender:'female', runs:70, target_checkpoint:20 };
const femaleT20IForecast = runtime.predictInningsScore(femaleT20IHeadBundle, femaleT20IState);
assert.equal(femaleT20IForecast.predicted_remaining_runs, 60);
assert.equal(femaleT20IForecast.predicted_runs, 130);
const maleT20IForecast = runtime.predictInningsScore(femaleT20IHeadBundle, {...femaleT20IState, gender:'male'});
assert.equal(maleT20IForecast.predicted_remaining_runs, 10);
const femaleLeagueForecast = runtime.predictInningsScore(femaleT20IHeadBundle, {...femaleT20IState, fmt:'T20_LEAGUE'});
assert.equal(femaleLeagueForecast.predicted_remaining_runs, 10);
console.log('Checkpoint browser feature and probability tests passed');

// Regression: Women's T20I must use the same shared projection head, not a
// second unvalidated female-only head that can silently drift from training.
const sharedT20IProjectionBundle = {
  model_type: 'checkpoint_scenario_browser_numeric_v1',
  features: { count: 3, categorical_indices: {}, numeric_indices: {runs:0, wickets:1, target_checkpoint:2} },
  inference_profiles: { batting:{}, bowling:{}, venue:{}, matchup:{}, competition:{}, format:{}, venue_batting_bowling_scenarios:{} },
  innings_score_projection: {
    features: { count: 3, categorical_indices: {}, numeric_indices: {runs:0, wickets:1, target_checkpoint:2} },
    model: { features_info: { float_features: [{feature_index:0},{feature_index:1},{feature_index:2}] }, scale_and_bias: [1,[0]],
      oblivious_trees: [{ splits: [], leaf_values: [142] }] }
  },
  female_t20i_innings_score_projection: {
    features: { count: 3, categorical_indices: {}, numeric_indices: {runs:0, wickets:1, target_checkpoint:2} },
    model: { features_info: { float_features: [{feature_index:0},{feature_index:1},{feature_index:2}] }, scale_and_bias: [1,[0]],
      oblivious_trees: [{ splits: [], leaf_values: [17] }] }
  }
};
const womensT20IForecast = runtime.predictInningsScore(sharedT20IProjectionBundle, {
  fmt:'T20I', gender:'female', competition:'Womens T20I', venue:'Ground',
  batting_team:'South Africa Women', bowling_team:'India Women',
  innings:1, checkpoint:0, runs:0, wickets:0, target_checkpoint:20
});
assert.equal(womensT20IForecast.model_predicted_remaining_runs, 142,
  'Women's T20I must route through the shared innings_score_projection head');
