'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const { CURRENT_SEASON, MAX_ROUND } = require('../lib/season');

const read = file => fs.readFileSync(path.join(__dirname, '..', '..', file), 'utf8');

test('member saves use the same season as the pipeline and the published forecast', () => {
    const pipelineSeason = Number(read('config/settings.py').match(/^CURRENT_SEASON\b.*=\s*(\d{4})/m)[1]);
    assert.equal(CURRENT_SEASON, pipelineSeason);
    assert.equal(JSON.parse(read('web/public/data/predictions.json')).season, CURRENT_SEASON);
});

test('every calendar round can be saved, in the API and in the database', () => {
    const lastRound = Math.max(...JSON.parse(read('data/seed/races.json')).races.map(race => race.round));
    assert.ok(lastRound <= MAX_ROUND);
    const migration = read('infrastructure/supabase/007_season_rollover.sql');
    const limits = [...migration.matchAll(/between 1 and (\d+)\)/g)].map(match => Number(match[1]));
    assert.deepEqual(limits, [MAX_ROUND, MAX_ROUND, MAX_ROUND]);
});
