/* Dependency-free evaluator for numerical-only CatBoost JSON models. */
(function (root) {
  'use strict';
  function sigmoid(value) {
    if (value >= 0) return 1 / (1 + Math.exp(-value));
    const exp = Math.exp(value); return exp / (1 + exp);
  }
  function validate(model) {
    if (!model || !Array.isArray(model.oblivious_trees) || !model.features_info) throw new TypeError('Invalid CatBoost JSON model');
    const features = model.features_info;
    if ((features.categorical_features || []).length || (features.ctrs || []).length) throw new Error('Browser runtime accepts numerical-only CatBoost models');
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
        const split = splits[i]; const value = Number(featureValues[split.float_feature_index]);
        if (Number.isFinite(value) && value > Number(split.border)) leafIndex |= (1 << i);
      }
      const leaf = tree.leaf_values && tree.leaf_values[leafIndex];
      if (!Number.isFinite(Number(leaf))) throw new Error('CatBoost leaf value is missing');
      sum += Number(leaf);
    }
    const sb = model.scale_and_bias || [1, [0]];
    return sum * Number(sb[0] ?? 1) + Number((sb[1] || [0])[0] ?? 0);
  }
  function predictProbability(model, featureValues) { return sigmoid(predictRaw(model, featureValues)); }
  const api = { validate, predictRaw, predictProbability, sigmoid };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (root) root.CatBoostJsonRuntime = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
