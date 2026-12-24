const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync('script.js', 'utf8');
const start = source.indexOf('// Keep frontend fixture-scope detection aligned with scripts/checkpoint_scenario_runtime.py.');
const end = source.indexOf('\nfunction checkpointManualStorageKey', start);
assert.ok(start >= 0 && end > start, 'checkpoint scope helpers must exist');

const context = {
  normalizeCricketTeamName(value) {
    return String(value || '').toLowerCase().replace(/&/g, ' and ')
      .replace(/[^a-z0-9]+/g, ' ').trim().replace(/\s+/g, ' ');
  },
  canonicalCricketTeamName(value) { return String(value || '').trim(); }
};
vm.runInNewContext(source.slice(start, end) + '\nthis.checkpointManualScope = checkpointManualScope;', context);
const classifyScope = context.checkpointManualScope;

function classify({format='T20', competition='Sri Lanka in India', team1='India', team2='Sri Lanka', gender='male'}={}) {
  return classifyScope({format_str:format, gender, competition:{title:competition}}, format, competition, {}, team1, team2);
}

assert.deepEqual(JSON.parse(JSON.stringify(classify())), {
  fmt:'T20I', competition:'International T20', gender:'male', supported:true
});
assert.deepEqual(JSON.parse(JSON.stringify(classify({
  team1:'India Women', team2:'Sri Lanka Women', gender:'female'
}))), {
  fmt:'T20I', competition:'International T20', gender:'female', supported:true
});
assert.deepEqual(JSON.parse(JSON.stringify(classify({format:'ODI'}))), {
  fmt:'ODI', competition:'International ODI', gender:'male', supported:true
});
assert.equal(classify({
  competition:'Unknown domestic series', team1:'Mumbai Indians', team2:'Chennai Super Kings'
}).supported, false);
assert.equal(classify({
  competition:'Indian Premier League', team1:'Mumbai Indians', team2:'Chennai Super Kings'
}).competition, 'Indian Premier League');

console.log('Checkpoint international fixture-scope regression tests passed');
