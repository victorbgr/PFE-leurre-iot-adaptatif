"""Policy boundary used unmodified by the live gateway and offline replay."""

import hmac
import json
import secrets
import time
from dataclasses import dataclass

from lab import brain
from lab.bandit import ContextualBandit, PROFILE_BASELINE
from lab.contract import ARCHIVES, BAIT, BASE, CATALOG, CHECK, CONTROL, TELEMETRY
from lab.plant import parse_command
from lab.workshop_content import SHEET_BY_TOPIC, datasheet, inventory

FILTERS = frozenset((TELEMETRY, CATALOG, BAIT, CONTROL, ARCHIVES, *SHEET_BY_TOPIC, "#", "+", "factory/#", "factory/+",
                     "factory/admin/+", "factory/admin/#", "factory/machinery/#",
                     "factory/machinery/+/telemetry", "factory/machinery/+/+", BASE + "/#"))


def catalog(profile, route, lure=None):
    entry = {"machine": "Chaudiere B-01", "telemetry": TELEMETRY, "assets": inventory()}
    if route == "clone":
        lure = lure or PROFILE_BASELINE.get(profile, "inventaire")
        if lure == "archives":
            entry.update(service="Archives de maintenance", document=BAIT)
        elif lure == "console":
            entry.update(service="Console de conduite", control=CONTROL)
        else:
            entry.update(service="Inventaire de ligne", equipment=["B-01", "P-01", "V-01"])
    return json.dumps(entry, separators=(",", ":")).encode()


@dataclass
class Observation:
    ts: float
    action: str
    topic: str
    profile: str
    route: str
    reason: str
    switched: bool
    latency_ms: float
    effect: str = ""
    reply: bytes | None = None
    lure: str = ""
    bandit_feedback: dict | None = None


class Session:
    def __init__(self, bandit=None):
        self.route = "real"
        self.profile = "normal"
        self.history = []
        self.marker = None
        self.explicit = None
        self.bandit = bandit or ContextualBandit()
        self.lure = None
        self.lure_profile = None
        self.lure_exposed = False
        self.followups = 0
        self.feedback_recorded = False

    def expose_lure(self):
        if self.lure is not None:
            self.lure_exposed = True

    def catalog_reply(self, profile, route):
        return catalog(profile, route, self.lure)

    def observe(self, action, topic="", payload=b"", *, send_clone=None, on_switch=None, ts=None):
        ts = time.time() if ts is None else ts
        self.history.append({"action": action, "topic": topic, "ts": ts})
        self.history = self.history[-128:]
        if (action, topic) in (("publish", CONTROL), ("subscribe", BAIT)):
            self.explicit = self.history[-1]
        history = self.history
        if self.explicit and self.explicit not in history:
            history = [self.explicit, *history]
        start = time.perf_counter_ns()
        decision = brain.decide(history, self.route)
        profile, route, reason = decision.profile, decision.route, decision.reason
        # This invariant is independent of model availability and confidence.
        if (action, topic) in (("publish", CONTROL), ("subscribe", BAIT)) and route != "clone":
            route = "clone"
            profile = "control" if topic == CONTROL else "credentials"
            reason = "Règle de sûreté : cette ressource n'existe que côté clone."
        if self.route == "clone":
            route = "clone"
        if route == "clone" and self.lure is None:
            self.lure_profile = profile
            self.lure = self.bandit.choose(profile)
        out = Observation(ts, action, topic, profile, route, reason, self.route != route,
                          (time.perf_counter_ns() - start) / 1e6)
        out.lure = self.lure or ""
        if out.switched and self.lure:
            out.reason += f" Présentation du clone choisie : {self.lure}."
        self.route, self.profile = route, profile
        if out.switched and on_switch:
            on_switch()
        if action == "subscribe" and topic == BAIT and route == "clone":
            self.marker = self.marker or "LAB-" + secrets.token_hex(8)
            out.reply = json.dumps({"document": "OT-214 · Contrôle de circulation",
                                    "note": "Vérifier la position de V-01 et relever le débit de retour avant pointage.",
                                    "marker": self.marker}).encode()
            out.effect = "marker_delivered"
        elif action == "subscribe" and topic == CATALOG:
            out.reply = self.catalog_reply(profile, route)
        elif action == "subscribe" and topic in SHEET_BY_TOPIC:
            out.reply = json.dumps(datasheet(SHEET_BY_TOPIC[topic])).encode()
        elif action == "subscribe" and topic == ARCHIVES:
            out.reply = json.dumps({"title": "Classeur de quart B",
                                    "orders": [{"id": "OT-214", "name": "Contrôle de circulation"}]}).encode()
        elif action == "subscribe" and topic not in FILTERS:
            out.effect = "denied"
        elif action == "publish":
            out.effect = "denied"
            if topic == CONTROL and route == "clone":
                command = parse_command(payload)
                if command and send_clone and send_clone(command):
                    out.effect = "clone_command"
            elif topic == CHECK and self.marker and hmac.compare_digest(payload, self.marker.encode()):
                out.effect = "marker_matched"

        # Count useful visitor actions only after the selected exhibit has
        # actually been exposed. The first routing trigger is never a reward.
        if self.lure_exposed and route == "clone":
            if action == "subscribe" and topic in (set(SHEET_BY_TOPIC) | {BAIT, ARCHIVES, TELEMETRY}):
                self.followups += 1
            elif action == "publish" and out.effect in {"marker_matched", "clone_command"}:
                self.followups += 1

        if action == "disconnect" and self.lure and self.lure_exposed and not self.feedback_recorded:
            reward = int(self.followups >= 2)
            self.bandit.update(self.lure_profile, self.lure, reward)
            out.bandit_feedback = {
                "profile": self.lure_profile,
                "arm": self.lure,
                "followups": self.followups,
                "reward": reward,
            }
            self.feedback_recorded = True
        return out
