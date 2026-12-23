import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import numpy as np
from catboost import CatBoostClassifier

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "scripts" / "catboost_json_runtime.js"


class CatBoostJsonRuntimeParityTests(unittest.TestCase):
    def test_numeric_model_matches_python_catboost(self):
        rng = np.random.default_rng(731)
        features = rng.normal(size=(240, 7))
        labels = ((features[:, 0] * 0.8 - features[:, 2] + features[:, 4] * 0.25) > 0).astype(int)
        model = CatBoostClassifier(iterations=35, depth=4, learning_rate=0.08, verbose=False,
                                   allow_writing_files=False, random_seed=19)
        model.fit(features, labels)
        with tempfile.TemporaryDirectory() as directory:
            model_path = Path(directory) / "model.json"
            input_path = Path(directory) / "input.json"
            model.save_model(str(model_path), format="json")
            sample = features[:40]
            expected = model.predict_proba(sample)[:, 1].tolist()
            input_path.write_text(json.dumps({"model": json.loads(model_path.read_text()), "rows": sample.tolist()}), encoding="utf-8")
            js = """
const fs = require('node:fs');
const runtime = require(process.argv[1]);
const input = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
process.stdout.write(JSON.stringify(input.rows.map(row => runtime.predictProbability(input.model, row))));
"""
            result = subprocess.run(["node", "-e", js, str(RUNTIME), str(input_path)], check=True, capture_output=True, text=True)
            actual = np.asarray(json.loads(result.stdout), dtype=float)
            np.testing.assert_allclose(actual, np.asarray(expected), rtol=1e-10, atol=1e-10)

    def test_rejects_categorical_ctr_model(self):
        model = {"features_info": {"categorical_features": [{}]}, "oblivious_trees": []}
        with tempfile.TemporaryDirectory() as directory:
            model_path = Path(directory) / "model.json"
            model_path.write_text(json.dumps(model), encoding="utf-8")
            js = "const r=require(process.argv[1]);const m=require(process.argv[2]);try{r.validate(m);process.exit(2)}catch(e){if(!/numerical-only/.test(e.message))process.exit(3)}"
            subprocess.run(["node", "-e", js, str(RUNTIME), str(model_path)], check=True)


if __name__ == "__main__":
    unittest.main()
