(function (root, factory) {
    const api = factory();
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
    else root.BoxBoxOptimizerScoring = api;
}(typeof window !== 'undefined' ? window : globalThis, function () {
    'use strict';

    function adjustmentDelta(item) {
        const delta = Number(item?.points_delta);
        return Number.isFinite(delta) ? delta : 0;
    }

    function adjustedRiskPoints(item) {
        const adjusted = Number(item?.expected_points_adjusted);
        if (Number.isFinite(adjusted)) return adjusted;
        const baseline = Number(item?.expected_points);
        return Number.isFinite(baseline) ? baseline + adjustmentDelta(item) : 0;
    }

    function adjustedProjectedPoints(item) {
        const baseline = Number(item?.projected_points);
        if (Number.isFinite(baseline)) return baseline + adjustmentDelta(item);
        return adjustedRiskPoints(item);
    }

    function basisPointsFor(item, basis = 'balanced') {
        const risk = adjustedRiskPoints(item);
        const proj = adjustedProjectedPoints(item);
        if (basis === 'projected') return proj;
        if (basis === 'risk_adjusted') return risk;
        return (proj + risk) / 2;
    }

    // Average score with every simulated outcome below zero lifted to zero.
    // mc_total_bins holds the mean of 20 equal slices of the simulated scores,
    // recentred here on `mean`. Forecasts saved without bins clamp the average.
    function noNegativePoints(item, mean) {
        const bins = item?.mc_total_bins;
        if (!Array.isArray(bins) || !bins.length) return Math.max(0, mean);
        const shift = mean - bins.reduce((sum, value) => sum + value, 0) / bins.length;
        return bins.reduce((sum, value) => sum + Math.max(0, value + shift), 0) / bins.length;
    }

    // The lineup search asks for the same picks a million times, so remember the
    // gain until a What-If change moves the pick's expected points.
    const gainCache = new WeakMap();
    function noNegativeGain(item) {
        const risk = adjustedRiskPoints(item);
        let cached = gainCache.get(item);
        if (!cached || cached.risk !== risk) {
            cached = { risk, gain: noNegativePoints(item, risk) - risk };
            gainCache.set(item, cached);
        }
        return cached.gain;
    }

    function adjustedBasisPoints(item, chip, basis = 'balanced') {
        const pts = basisPointsFor(item, basis);
        if (chip !== 'no_negative') return pts;
        // The protection is worth the same on every basis, so add its expected
        // gain rather than recentring the spread on the no-surprises projection.
        return Math.max(0, pts + noNegativeGain(item));
    }

    function intervalPoints(item, key, chip) {
        let pts;
        if (key === 'p5') pts = item.mc_total_p5;
        else if (key === 'p95') pts = item.mc_total_p95;
        else pts = item.mc_total_mean;
        if (typeof pts !== 'number') pts = (typeof item.expected_points === 'number') ? item.expected_points : 0;
        if (chip !== 'no_negative') return pts;
        return key === 'p5' || key === 'p95' ? Math.max(0, pts) : noNegativePoints(item, pts);
    }

    // Seven picks do not all have their worst day together, so adding up each
    // pick's P5 gives a floor no team reaches. Combine the distances from the
    // mean as a root sum of squares instead. A constructor's score contains both
    // its drivers' scores; 0.68 is their simulated correlation (2026 R7-R25).
    const OWN_CONSTRUCTOR_CORRELATION = 0.68;

    function teamSpread(picks, key, chip) {
        const parts = picks.map(({ item, weight }) => ({
            item,
            size: weight * (intervalPoints(item, key, chip) - intervalPoints(item, 'mean', chip)),
        }));
        let variance = parts.reduce((sum, part) => sum + part.size ** 2, 0);
        for (const driver of parts) {
            if (!driver.item.driver_id) continue;
            for (const team of parts) {
                if (!team.item.driver_id && team.item.constructor_id === driver.item.constructor) {
                    variance += 2 * OWN_CONSTRUCTOR_CORRELATION * driver.size * team.size;
                }
            }
        }
        return Math.sqrt(Math.max(0, variance));
    }

    function getBoostTargets(drivers, chip, basis) {
        const sorted = [...drivers].sort((a, b) => adjustedBasisPoints(b, chip, basis) - adjustedBasisPoints(a, chip, basis));
        return {
            primary: sorted[0] || null,
            secondary: (chip === '3x_boost' && sorted.length > 1) ? sorted[1] : null,
        };
    }

    function scoreTeamPicks(drivers, constructorsList, chip, basis = 'balanced') {
        const { primary, secondary } = getBoostTargets(drivers, chip, basis);
        const primaryId = primary ? primary.driver_id : null;
        const secondaryId = secondary ? secondary.driver_id : null;

        const primaryExtra = chip === '3x_boost' ? 2 : 1;
        let expected = 0;
        for (const driver of drivers) expected += adjustedBasisPoints(driver, chip, basis);
        for (const team of constructorsList) expected += adjustedBasisPoints(team, chip, basis);
        if (primary) expected += primaryExtra * adjustedBasisPoints(primary, chip, basis);
        if (secondary) expected += adjustedBasisPoints(secondary, chip, basis);

        // The optimizer scores over a million teams and reads only the expected
        // total, so the range is worked out when something asks for it.
        const range = () => {
            const picks = [
                ...drivers.map(item => ({
                    item,
                    weight: item === primary ? 1 + primaryExtra : item === secondary ? 2 : 1,
                })),
                ...constructorsList.map(item => ({ item, weight: 1 })),
            ];
            const mean = picks.reduce((sum, { item, weight }) => sum + weight * intervalPoints(item, 'mean', chip), 0);
            const floor = mean - teamSpread(picks, 'p5', chip);
            return {
                floor: chip === 'no_negative' ? Math.max(0, floor) : floor,
                ceiling: mean + teamSpread(picks, 'p95', chip),
            };
        };

        return {
            expected,
            get floor() { return range().floor; },
            get ceiling() { return range().ceiling; },
            boostedDriverId: primaryId,
            secondBoostedDriverId: secondaryId,
        };
    }

    return Object.freeze({ basisPointsFor, adjustedBasisPoints, intervalPoints, noNegativePoints, scoreTeamPicks });
}));
