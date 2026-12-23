'use strict';

// The season members save teams for. Change it together with CURRENT_SEASON in
// config/settings.py; web/tests/season.test.js fails while the two differ.
const CURRENT_SEASON = 2026;

// Internal round numbers keep cancelled races, so they can pass the race count
// (2026 ended at round 25). The database checks in migration 007 use this limit.
const MAX_ROUND = 30;

module.exports = { CURRENT_SEASON, MAX_ROUND };
