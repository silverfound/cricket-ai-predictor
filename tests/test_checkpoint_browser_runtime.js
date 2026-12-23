const assert = require('node:assert/strict');
const runtime = require('../scripts/catboost_json_runtime.js');
const bundle = {
  model_type: 'checkpoint_scenario_browser_numeric_v1',
  features: { count: 2, categorical_indices: { format: { ODI: 0 } }, numeric_indices: { checkpoint: 1 } },
  model: { features_info: { float_features: [{feature_index:0},{feature_index:1}] }, scale_and_bias: [1,[0]],
    oblivious_trees: [{ splits: [{split_type:'FloatFeature',float_feature_index:1,border:20}], leaf_values: [-0.5,0.5] }] },
  calibrator: { coefficient: 1.1, intercept: 0.1 },
  inference_profiles: { batting:{}, bowling:{}, venue:{}, matchup:{}, competition:{}, format:{} }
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
assert.equal(firstInningsForecast.predicted_runs, 180);
assert.equal(firstInningsForecast.feature_vector[1], 30);
const secondInningsForecast = runtime.predictInningsScore(projectionBundle, {...state, innings: 2, target: 185});
assert.equal(secondInningsForecast.innings, 2);
assert.equal(secondInningsForecast.target, 185);
assert.equal(secondInningsForecast.predicted_runs, 180);
assert.throws(() => runtime.predictInningsScore(projectionBundle, {...state, innings: 2, target: 0}), /target is required/);
assert.throws(() => runtime.predictFirstInningsScore(bundle, state), /not included/);
assert.throws(() => runtime.predictCheckpoint({...bundle, model_type:'bad'}, state), /unsupported version/);
console.log('Checkpoint browser feature and probability tests passed');
