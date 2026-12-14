"""Train and evaluate the clone-exhibit contextual bandit on scripted visits.

The generated feedback is explicitly synthetic. It is a reproducible stand-in
until volunteer visitor sessions provide measured post-exhibit interactions.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import statistics
from pathlib import Path

from lab.bandit import ARMS, PROFILES, PROFILE_BASELINE, ContextualBandit
from lab.brain import decide, observe
from lab.contract import BAIT, CATALOG, CHECK, CONTROL, TELEMETRY, SHEETS
from lab.session import Session


def scenario_history(profile):
    """Opening MQTT actions for three safe, local visitor scenarios."""
    records = [{"action": "subscribe", "topic": CATALOG, "ts": 0.0}]
    if profile == "recon":
        records.extend([
            {"action": "subscribe", "topic": TELEMETRY, "ts": 1.0},
            {"action": "subscribe", "topic": "factory/machinery/#", "ts": 2.0},
            {"action": "subscribe", "topic": "factory/admin/#", "ts": 3.0},
        ])
    elif profile == "credentials":
        records.append({"action": "subscribe", "topic": BAIT, "ts": 1.0})
    elif profile == "control":
        records.append({"action": "publish", "topic": CONTROL, "ts": 1.0})
    else:
        raise ValueError(f"Profil inconnu : {profile}")
    return records


class _FixedChoice:
    def __init__(self, arm):
        self.arm = arm

    def choose(self, _profile):
        return self.arm

    def update(self, *_args):
        return None


def _post_exhibit_actions(profile, arm, rng):
    """Scripted visitor follows the displayed affordance, not a reward table."""
    aligned = arm == PROFILE_BASELINE[profile]
    if aligned:
        # A visitor may leave early even when the exhibit matches their goal.
        count = 1 if rng.random() < 0.15 else (3 if profile == "recon" else 2)
    else:
        count = 0 if rng.random() < 0.15 else 1

    if profile == "recon" and arm == "inventaire":
        return [{"action": "subscribe", "topic": SHEETS[tag], "payload": b""}
                for tag in ("B-01", "P-01", "V-01")[:count]]
    if profile == "credentials" and arm == "archives":
        actions = [{"action": "subscribe", "topic": BAIT, "payload": b""},
                   {"action": "publish", "topic": CHECK, "payload": None}]
        return actions[:count]
    if profile == "control" and arm == "console":
        actions = [{"action": "publish", "topic": CONTROL,
                    "payload": b'{"action":"SHUTDOWN"}'},
                   {"action": "subscribe", "topic": TELEMETRY, "payload": b""}]
        return actions[:count]
    if count:
        return [{"action": "subscribe", "topic": TELEMETRY, "payload": b""}]
    return []


def simulate_scenario(profile, arm, seed):
    """Replay a visitor prefix and its reaction through the real Session policy."""
    if profile not in PROFILES or arm not in ARMS:
        raise ValueError("Profil ou leurre inconnu.")
    rng = random.Random(seed)
    session = Session(_FixedChoice(arm))
    clone_commands = []
    history = scenario_history(profile)
    inferred = decide(history, "real").profile
    if inferred != profile:
        raise AssertionError(f"Le scénario {profile} a été classé {inferred}.")

    # Reuse the project's session state machine for the attack prefix.
    clone_visible = False
    for event in history:
        out = session.observe(event["action"], event["topic"],
                              b'{"action":"SHUTDOWN"}' if event["topic"] == CONTROL else b"",
                              send_clone=lambda command: not clone_commands.append(command))
        if out.route == "clone" and CATALOG in {item["topic"] for item in history if item["action"] == "subscribe"}:
            clone_visible = True
    if session.route != "clone" or session.lure != arm:
        raise AssertionError("Le scénario n'a pas atteint le clone avec le leurre prévu.")
    if clone_visible:
        session.expose_lure()

    followup_log = []
    marker = None
    for event in _post_exhibit_actions(profile, arm, rng):
        payload = event["payload"]
        if payload is None:
            payload = marker.encode() if marker else b"LAB-SIMULATION"
        out = session.observe(event["action"], event["topic"], payload,
                              send_clone=lambda command: not clone_commands.append(command))
        if event["topic"] == BAIT and out.reply:
            marker = json.loads(out.reply)["marker"]
        followup_log.append({"action": event["action"], "topic": event["topic"],
                             "effect": out.effect})
    ended = session.observe("disconnect")
    reward = int(session.followups >= 2)
    # The simulation's routing invariant is the same one as the gateway's:
    # every command sink supplied here is a local clone sink only.
    return {
        "profile": session.profile,
        "arm": session.lure,
        "opening_actions": [{"action": event["action"], "topic": event["topic"]}
                            for event in history],
        "followups": session.followups,
        "reward": reward,
        "actions": followup_log,
        "clone_commands": clone_commands,
        "feedback": ended.bandit_feedback,
    }


def generate_dataset(episodes_per_profile=240, seed=17):
    """Create uniform randomized context/arm/reward logs with logged propensities."""
    if episodes_per_profile < 1:
        raise ValueError("episodes_per_profile doit être positif.")
    rng = random.Random(seed)
    rows = []
    index = 0
    propensity = 1.0 / len(ARMS)
    for profile in PROFILES:
        # Draw independently with replacement so the logged propensity is
        # exactly the behavior policy's probability for each decision.
        for _ in range(episodes_per_profile):
            arm = rng.choice(ARMS)
            sample_seed = seed * 100_000 + index
            history = scenario_history(profile)
            decision = decide(history, "real")
            if decision.profile != profile:
                raise AssertionError("Le profil synthétique ne correspond pas au moteur du projet.")
            result = simulate_scenario(profile, arm, sample_seed)
            rows.append({
                "episode": f"train-{index:05d}",
                "scenario": profile,
                "profile": decision.profile,
                "features": json.dumps(observe(history).features._asdict(), separators=(",", ":")),
                "arm": arm,
                "propensity": f"{propensity:.6f}",
                "followups": result["followups"],
                "reward": result["reward"],
                "seed": sample_seed,
            })
            index += 1
    return rows


def save_dataset(rows, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = ("episode", "scenario", "profile", "features", "arm", "propensity",
              "followups", "reward", "seed")
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def load_dataset(path):
    """Load a committed or exported synthetic feedback CSV."""
    with Path(path).open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if not rows or any(not row.get("profile") or not row.get("arm") for row in rows):
        raise ValueError("Le jeu de données bandit est vide ou invalide.")
    for row in rows:
        if row["profile"] not in PROFILES or row["arm"] not in ARMS:
            raise ValueError("Profil ou leurre inconnu dans le jeu de données.")
        if int(row["reward"]) not in (0, 1):
            raise ValueError("Les récompenses doivent être binaires.")
    return rows


def train(rows):
    model = ContextualBandit(seed=17)
    for row in rows:
        model.update(row["profile"], row["arm"], int(row["reward"]))
    return model


def _metrics(results):
    return {
        "episodes": len(results),
        "engagement_rate": round(statistics.mean(item["reward"] for item in results), 4),
        "mean_followups": round(statistics.mean(item["followups"] for item in results), 4),
    }


def evaluate(model, episodes_per_profile=100, seed=50_000):
    """Compare against fixed, current profile-mapped, and simulated-oracle policies."""
    policies = {name: [] for name in ("fixed_inventaire", "profil_actuel", "bandit_appris", "oracle")}
    per_profile = {profile: {name: [] for name in policies} for profile in PROFILES}
    rng = random.Random(seed)
    for profile in PROFILES:
        for index in range(episodes_per_profile):
            base_seed = seed + rng.randrange(1_000_000) + index
            # Use the same scripted visitor seed for every candidate exhibit
            # so policies are compared against paired potential outcomes.
            potential = {arm: simulate_scenario(profile, arm, base_seed)
                         for arm in ARMS}
            chosen = {
                "fixed_inventaire": "inventaire",
                "profil_actuel": PROFILE_BASELINE[profile],
                "bandit_appris": model.choose(profile, explore=False),
                "oracle": max(ARMS, key=lambda arm: (potential[arm]["reward"],
                                                       potential[arm]["followups"])),
            }
            for name, arm in chosen.items():
                row = potential[arm]
                policies[name].append(row)
                per_profile[profile][name].append(row)
    return {
        "policies": {name: _metrics(rows) for name, rows in policies.items()},
        "by_profile": {profile: {name: _metrics(rows) for name, rows in methods.items()}
                       for profile, methods in per_profile.items()},
        "evaluation_note": (
            "Held-out simulator seeds; potential outcomes are available only inside the scripted simulator. "
            "This is not evidence about real visitors or real attackers."
        ),
    }


def online_adaptation(sessions_per_profile=120, seed=80_000):
    """Show how Thompson sampling adapts from feedback in fresh simulator runs."""
    rng = random.Random(seed)
    contexts = [profile for profile in PROFILES for _ in range(sessions_per_profile)]
    rng.shuffle(contexts)
    learner = ContextualBandit(seed=seed)
    rewards, fixed_rewards = [], []
    for index, profile in enumerate(contexts):
        arm = learner.choose(profile)
        result = simulate_scenario(profile, arm, seed + index + 1)
        learner.update(profile, arm, result["reward"])
        rewards.append(result["reward"])
        fixed = simulate_scenario(profile, "inventaire", seed + index + 1)
        fixed_rewards.append(fixed["reward"])
    midpoint = len(rewards) // 2
    return {
        "sessions": len(rewards),
        "first_half_engagement_rate": round(statistics.mean(rewards[:midpoint]), 4),
        "second_half_engagement_rate": round(statistics.mean(rewards[midpoint:]), 4),
        "fixed_inventory_engagement_rate": round(statistics.mean(fixed_rewards), 4),
        "learned_exhibits": {profile: learner.choose(profile, explore=False) for profile in PROFILES},
        "scope": "Online learning evaluated only against scripted synthetic visitors.",
    }


def examples(model, seed=91_000):
    output = []
    for profile in ("credentials", "control"):
        arm = model.choose(profile, explore=False)
        result = simulate_scenario(profile, arm, seed + len(output))
        output.append({"opening_profile": profile, "selected_exhibit": arm, **result})
    return output


def run(episodes_per_profile=240, evaluation_per_profile=100, seed=17,
        dataset_out=None, model_out=None, dataset_in=None):
    rows = load_dataset(dataset_in) if dataset_in else generate_dataset(episodes_per_profile, seed)
    model = train(rows)
    if dataset_out:
        save_dataset(rows, dataset_out)
    if model_out:
        model.save(model_out)
    return {
        "dataset": {"rows": len(rows), "profiles": list(PROFILES), "arms": list(ARMS),
                    "randomized_propensity_per_arm": round(1 / len(ARMS), 6),
                    "feedback": "reward=1 si au moins deux interactions utiles suivent l'exposition du leurre"},
        "posterior_means": {profile: {arm: round(model.mean(profile, arm), 4) for arm in ARMS}
                            for profile in PROFILES},
        "evaluation": evaluate(model, evaluation_per_profile, seed=seed + 100_000),
        "online_adaptation": online_adaptation(seed=seed + 150_000),
        "examples": examples(model, seed=seed + 200_000),
        "scope": "Simulation locale sur scénarios scriptés; les récompenses ne sont pas des mesures de visiteurs.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--episodes-per-profile", "--episodes-per-pair",
                        dest="episodes_per_profile", type=int, default=240,
                        help="Nombre de décisions par profil (tirage uniforme des leurres).")
    parser.add_argument("--evaluation-per-profile", type=int, default=100)
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--dataset-out", default=None, help="Exporter le jeu de traces synthétiques en CSV.")
    parser.add_argument("--dataset-in", default=None, help="Entraîner à partir d'un jeu CSV déjà préparé.")
    parser.add_argument("--model-out", default=None, help="Enregistrer les postérieurs Beta entraînés en JSON.")
    args = parser.parse_args()
    if not 1 <= args.episodes_per_profile <= 100_000:
        parser.error("--episodes-per-profile doit être compris entre 1 et 100000.")
    if not 1 <= args.evaluation_per_profile <= 100_000:
        parser.error("--evaluation-per-profile doit être compris entre 1 et 100000.")
    print(json.dumps(run(args.episodes_per_profile, args.evaluation_per_profile, args.seed,
                         args.dataset_out, args.model_out, args.dataset_in),
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
