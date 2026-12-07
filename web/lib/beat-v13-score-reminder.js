'use strict';

const { entryRequest } = require('./beat-v13-entries');
const { buildConfirmedLeaderboardEntries, loadV13Record } = require('./beat-v13-leaderboard');
const { getConfig, isValidEmail, resendRequest } = require('./email-subscriptions');
const { getPublicLeagueLeaderboard } = require('./f1-fantasy');

const REPLY_TO = 'boxboxf1fantasy@gmail.com';
const LEAGUE_URL = 'https://fantasy.formula1.com/en/leagues/join/P1JZAGNMP04';

function scoreReminderEmail(email, config) {
    const dashboardUrl = new URL('/?v13=dashboard#beatbot', config.siteOrigin).href;
    return {
        from: config.from,
        to: [email],
        reply_to: REPLY_TO,
        subject: 'Beat V13: Link your team or submit your 2026 score',
        text: [
            'Hi there,',
            'Thanks for entering Beat V13. The season is complete, and we’re still missing your official 2026 F1 Fantasy team score on the competition leaderboard.',
            '1. Join the Box Box F1 Fantasy league using code P1JZAGNMP04: ' + LEAGUE_URL,
            '2. Open the Beat V13 dashboard and use the email address you registered with to request an access link: ' + dashboardUrl,
            '3. Once signed in, search for your exact team name and choose the correct slot (T1, T2 or T3). The leaderboard uses your official full-season total.',
            'If you can’t link your team or the score still doesn’t show, reply with your exact team name, team slot and a screenshot showing your official 2026 full-season total so we can verify it.',
            'Thanks for taking part,\nQuintin\nBoxBoxF1Fantasy',
        ].join('\n\n'),
    };
}

async function sendBeatV13ScoreReminder(res, { send = false } = {}) {
    try {
        if (loadV13Record().through_round !== 25) {
            return res.status(409).json({ ok: false, message: 'The final V13 score is still pending.' });
        }
        const [entries, feed] = await Promise.all([
            entryRequest('beat_v13_entries?status=eq.confirmed&select=id,email_normalized,status,official_team_id,official_team_name,official_team_slot,team_link_status&order=id.asc'),
            getPublicLeagueLeaderboard(),
        ]);
        const competition = buildConfirmedLeaderboardEntries(entries, feed.teams);
        if (!competition.confirmed_count || !competition.scored_count) {
            return res.status(503).json({ ok: false, message: 'Confirmed entrants or official scores are unavailable.' });
        }
        const missingIds = new Set(competition.pending.map(entry => entry.id));
        const recipients = entries.filter(entry => missingIds.has(entry.id)).map(entry => entry.email_normalized);
        if (recipients.length !== missingIds.size || recipients.some(email => !isValidEmail(email))) {
            return res.status(409).json({ ok: false, message: 'The reminder recipient list could not be verified.' });
        }
        const counts = {
            confirmed: competition.confirmed_count,
            linked: competition.linked_count,
            scored: competition.scored_count,
            recipients: recipients.length,
        };
        if (!send || !recipients.length) return res.status(200).json({ ok: true, ...counts, sent: 0 });
        if (recipients.length > 100) {
            return res.status(409).json({ ok: false, ...counts, message: 'The recipient list exceeds the single-batch limit.' });
        }
        const config = getConfig();
        const batch = await resendRequest('/emails/batch', config.apiKey, {
            method: 'POST',
            headers: { 'Idempotency-Key': 'beat-v13-2026-final-score-reminder' },
            body: recipients.map(email => scoreReminderEmail(email, config)),
        });
        const sent = Array.isArray(batch?.data) ? batch.data.filter(email => email.id).length : 0;
        return res.status(sent === recipients.length ? 200 : 502).json({
            ok: sent === recipients.length, ...counts, sent,
        });
    } catch (error) {
        console.error('Beat V13 score reminder failed:', error.status || error.name);
        return res.status(502).json({ ok: false, message: 'Beat V13 score reminder failed.' });
    }
}

module.exports = { sendBeatV13ScoreReminder };
