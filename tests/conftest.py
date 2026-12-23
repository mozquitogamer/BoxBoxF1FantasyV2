"""Shared fixtures that pin finished-season tests to the round they describe."""
import json

import pytest

from config.settings import SEED_DIR


@pytest.fixture
def prices_after(tmp_path):
    """Return a price file as it stood after a round, so later moves cannot change a test."""
    def build(round_num):
        data = json.loads((SEED_DIR / "fantasy_prices.json").read_text(encoding="utf-8"))
        data["price_history"] = {key: value for key, value in data["price_history"].items()
                                 if int(key) <= round_num}
        data["price_after_round"] = round_num
        # The field changes with substitutions; use the assets priced that round.
        for group in ("drivers", "constructors"):
            data[group] = {key: {**data[group].get(key, {}), "current_price": price}
                           for key, price in data["price_history"][str(round_num)][group].items()}
        path = tmp_path / f"prices_after_{round_num}.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path
    return build


@pytest.fixture
def uncorrected_v13_history(monkeypatch):
    """Stop V13's superseded ledger at R22.

    Decisions from R23 on were made with the corrected ledger's budget, so they
    cannot be settled against the earlier uncorrected one.
    """
    from pipeline import build_v13_manager as v13
    original = v13._live_decision
    monkeypatch.setattr(v13, "_live_decision",
                        lambda round_num, phase: None if round_num > 22 else original(round_num, phase))
