"""Contextual Thompson sampler for choosing a clone exhibit.

The context is the profile estimated from the opening MQTT prefix. Rewards are
binary and describe continued interaction with the clone after its exhibit is
shown; they never authorize a command or change routing safety rules.
"""

from __future__ import annotations

import json
import random
from pathlib import Path

PROFILES = ("recon", "credentials", "control")
ARMS = ("inventaire", "archives", "console")
PROFILE_BASELINE = {
    "recon": "inventaire",
    "credentials": "archives",
    "control": "console",
}
MODEL_SCHEMA = "clone-exhibit-bandit-v1"


class ContextualBandit:
    """Independent Beta-Bernoulli posteriors for each profile/exhibit pair."""

    def __init__(self, state=None, *, seed=None):
        self.rng = random.Random(seed)
        self.state = {p: {a: [1.0, 1.0] for a in ARMS} for p in PROFILES}
        if state:
            self.load_state(state)

    @classmethod
    def from_file(cls, path, *, seed=None):
        if not path:
            return cls(seed=seed)
        try:
            payload = json.loads(Path(path).read_text(encoding="utf-8"))
            if payload.get("schema") != MODEL_SCHEMA:
                return cls(seed=seed)
            return cls(payload.get("state"), seed=seed)
        except (OSError, ValueError, TypeError):
            return cls(seed=seed)

    def load_state(self, state):
        for profile in PROFILES:
            for arm in ARMS:
                pair = state.get(profile, {}).get(arm)
                if (isinstance(pair, (list, tuple)) and len(pair) == 2
                        and all(isinstance(x, (int, float)) and x >= 1 for x in pair)):
                    self.state[profile][arm] = [float(pair[0]), float(pair[1])]

    def choose(self, profile, *, explore=True):
        if profile not in PROFILES:
            return "inventaire"
        if not explore:
            return max(ARMS, key=lambda arm: self.mean(profile, arm))
        draws = {
            arm: self.rng.betavariate(*self.state[profile][arm])
            for arm in ARMS
        }
        return max(ARMS, key=draws.__getitem__)

    def mean(self, profile, arm):
        alpha, beta = self.state[profile][arm]
        return alpha / (alpha + beta)

    def update(self, profile, arm, reward):
        if profile not in PROFILES or arm not in ARMS or reward not in (0, 1, False, True):
            raise ValueError("Feedback de bandit invalide.")
        counts = self.state[profile][arm]
        counts[0 if int(reward) else 1] += 1.0

    def export_state(self):
        return {p: {a: list(self.state[p][a]) for a in ARMS} for p in PROFILES}

    def save(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps({"schema": MODEL_SCHEMA, "state": self.export_state()},
                                         ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
