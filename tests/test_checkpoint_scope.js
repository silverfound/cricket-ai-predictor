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

function classify({format='T20', competition='Sri Lanka in India', team1='India', team2='Sri Lanka', gender='male', venue='Barabati Stadium', payload={}}={}) {
  return classifyScope({format_str:format, gender, competition:{title:competition}, venue:{name:venue}}, format, competition,
    payload, team1, team2);
}
function summary(scope) {
  return {fmt:scope.fmt, competition:scope.competition, gender:scope.gender, supported:scope.supported};
}

assert.deepEqual(summary(classify()), {
  fmt:'T20I', competition:'International T20', gender:'male', supported:true
});
assert.deepEqual(summary(classify({
  team1:'India Women', team2:'Sri Lanka Women', gender:'female'
})), {
  fmt:'T20I', competition:'International T20', gender:'female', supported:true
});
assert.deepEqual(summary(classify({format:'ODI'})), {
  fmt:'ODI', competition:'International ODI', gender:'male', supported:true
});
assert.equal(classify({
  competition:'Unknown domestic series', team1:'Mumbai Indians', team2:'Chennai Super Kings'
}).supported, false);
assert.equal(classify({
  competition:'Indian Premier League', team1:'Mumbai Indians', team2:'Chennai Super Kings'
}).competition, 'Indian Premier League');
assert.equal(classify({
  competition:'IPL', team1:'Mumbai Indians', team2:'Chennai Super Kings'
}).fmt, 'T20_LEAGUE');
assert.equal(classify({
  competition:'Pakistan Super League', team1:'Lahore Qalandars', team2:'Karachi Kings'
}).competition, 'Pakistan Super League');
assert.equal(classify({
  competition:'Big Bash League', team1:'Sydney Sixers', team2:'Melbourne Stars'
}).competition, 'Big Bash League');
assert.equal(classify({
  competition:'Caribbean Premier League', team1:'Trinbago Knight Riders', team2:'Guyana Amazon Warriors'
}).competition, 'Caribbean Premier League');
assert.equal(classify({
  competition:'Sri Lanka in India', team1:'India', team2:'Sri Lanka',
  payload:{format:'T20I',competition:'International T20',competition_type:'international',teams:['India','Sri Lanka'],venue:'Barabati Stadium'}
}).fmt, 'T20I');
assert.equal(classify({venue:''}).supported, false);

console.log('Checkpoint international fixture-scope regression tests passed');
