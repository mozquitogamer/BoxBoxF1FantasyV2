'use strict';

const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');

function numberOrZero(value) {
    const number = Number(value);
    return Number.isFinite(number) ? number : 0;
}

function cleanTeamName(value) {
    return String(value || '').replace(/\s+/g, ' ').trim().slice(0, 100);
}

function firstValue(row, keys) {
    if (!row || typeof row !== 'object') return null;
    for (const key of keys) {
        const value = row[key];
        if (value !== undefined && value !== null && value !== '') return value;
    }
    return null;
}

function integerOrNull(value, minimum = 1) {
    const number = Number(value);
    return Number.isInteger(number) && number >= minimum ? number : null;
}

function normalizeEntrant(entry) {
    const row = entry && typeof entry === 'object' ? entry : {};
    const status = String(firstValue(row, ['status', 'entry_status', 'registration_status']) || '').trim().toLowerCase();
    const confirmedAt = firstValue(row, ['confirmed_at', 'confirmedAt', 'email_confirmed_at', 'verified_at', 'registered_at']);
    const confirmed = !['pending', 'withdrawn'].includes(status)
        && (Boolean(confirmedAt) || ['confirmed', 'verified'].includes(status));

    const officialTeamId = String(firstValue(row, [
        'official_team_id', 'officialTeamId', 'f1_team_id', 'f1TeamId', 'team_id', 'teamId',
    ]) || '').trim();
    const officialTeamName = cleanTeamName(firstValue(row, [
        'official_team_name', 'officialTeamName', 'f1_team_name', 'f1TeamName', 'team_name', 'teamName',
    ]));
    const teamSlot = integerOrNull(firstValue(row, [
        'official_team_slot', 'officialTeamSlot', 'f1_team_slot', 'f1TeamSlot', 'team_slot', 'teamSlot', 'slot',
    ]));
    const linkStatus = String(firstValue(row, ['team_link_status', 'teamLinkStatus', 'f1_team_status', 'f1TeamStatus']) || 'active').toLowerCase();
    const linked = Boolean(officialTeamId && officialTeamName && teamSlot && teamSlot <= 3)
        && ['active'].includes(linkStatus);

    return {
        id: String(firstValue(row, ['id', 'entry_id', 'entryId']) || '').trim(),
        confirmed,
        linked,
        official_team_id: officialTeamId,
        official_team_name: officialTeamName,
        team_slot: teamSlot,
    };
}

function normalizeFeedTeam(team) {
    const row = team && typeof team === 'object' ? team : {};
    const id = String(firstValue(row, ['id', 'team_id', 'teamId', 'official_team_id']) || '').trim();
    const name = cleanTeamName(firstValue(row, ['name', 'team_name', 'teamName', 'official_team_name']));
    const slot = integerOrNull(firstValue(row, ['slot', 'team_slot', 'teamSlot']));
    const points = firstValue(row, [
        'points', 'overall_points', 'overallPoints', 'total_points', 'totalPoints', 'ovpoints', 'ovPoints',
    ]);
    if (!id || !name || !slot || slot > 3 || points === null || !Number.isFinite(Number(points))) return null;
    return {
        id,
        name,
        slot,
        points: Number(points),
        rank: integerOrNull(firstValue(row, [
            'rank', 'league_rank', 'leagueRank', 'overall_rank', 'overallRank', 'ovrank', 'ovRank',
        ])),
    };
}

function buildConfirmedLeaderboardEntries(entries, feedTeams) {
    const confirmed = (Array.isArray(entries) ? entries : []).map(normalizeEntrant).filter(entry => entry.confirmed);
    const teamsByIdAndSlot = new Map((Array.isArray(feedTeams) ? feedTeams : [])
        .map(normalizeFeedTeam).filter(Boolean).map(team => [`${team.id}:${team.slot}`, team]));
    const teams = [];
    const pending = [];
    let linkedCount = 0;

    for (const entry of confirmed) {
        if (entry.linked) linkedCount += 1;
        const key = `${entry.official_team_id}:${entry.team_slot}`;
        const team = entry.linked ? teamsByIdAndSlot.get(key) : null;
        if (team) {
            teams.push(team);
            teamsByIdAndSlot.delete(key);
        } else {
            pending.push(entry);
        }
    }

    return {
        teams,
        pending,
        confirmed_count: confirmed.length,
        linked_count: linkedCount,
        scored_count: teams.length,
    };
}

function buildPendingRows(entries) {
    return entries.map(entry => ({
        kind: 'pending',
        team_ref: teamReference({ id: `pending:${entry.id}` }),
        team_name: entry.linked ? entry.official_team_name : null,
        rank: null,
        points: null,
        margin_vs_v13: null,
        status: entry.linked ? 'awaiting_score' : 'awaiting_team',
    }));
}

function teamReference(team) {
    return crypto.createHash('sha256')
        .update(`${String(team.id || '')}:${Number(team.slot || 0)}`)
        .digest('hex')
        .slice(0, 24);
}

function assignRanks(rows) {
    let previousPoints = null;
    let previousRank = 0;
    return rows.map((row, index) => {
        const rank = previousPoints === row.points ? previousRank : index + 1;
        previousPoints = row.points;
        previousRank = rank;
        return { ...row, rank };
    });
}

function buildLeaderboard(teams, v13Record) {
    const v13Points = numberOrZero(v13Record?.points);
    const communityRows = (Array.isArray(teams) ? teams : [])
        .map(team => ({
            kind: 'community',
            team_ref: teamReference(team),
            team_name: cleanTeamName(team.name),
            points: numberOrZero(team.points),
            official_league_rank: Number.isFinite(Number(team.rank)) && Number(team.rank) > 0
                ? Number(team.rank)
                : null,
        }))
        .filter(team => team.team_name);

    const ranked = assignRanks([
        ...communityRows,
        {
            kind: 'v13',
            team_ref: 'v13',
            team_name: 'V13',
            points: v13Points,
            official_league_rank: null,
        },
    ].sort((left, right) => right.points - left.points || left.team_name.localeCompare(right.team_name)));

    return ranked.map(row => ({
        ...row,
        margin_vs_v13: row.kind === 'v13' ? 0 : row.points - v13Points,
    }));
}

function v13RecordFromData(data) {
    const livePoints = firstValue(data?.live_status, ['total_points', 'points']);
    const liveRound = integerOrNull(firstValue(data?.live_status, [
        'through_round', 'as_of_round',
    ]));
    const replayPoints = numberOrZero(data?.research_replay?.total_points);
    const replayRound = integerOrNull(data?.research_replay?.end_round) || 0;
    return {
        points: livePoints === null ? replayPoints : numberOrZero(livePoints),
        through_round: liveRound || replayRound || Number(data?.current_state?.as_of_round || 0),
        updated_at: data?.generated_at || null,
    };
}

function loadV13Record() {
    const filePath = path.join(__dirname, '..', 'public', 'data', 'v13_manager.json');
    const data = JSON.parse(fs.readFileSync(filePath, 'utf8'));
    return v13RecordFromData(data);
}

module.exports = {
    buildLeaderboard,
    buildConfirmedLeaderboardEntries,
    buildPendingRows,
    cleanTeamName,
    loadV13Record,
    normalizeEntrant,
    normalizeFeedTeam,
    teamReference,
    v13RecordFromData,
};
