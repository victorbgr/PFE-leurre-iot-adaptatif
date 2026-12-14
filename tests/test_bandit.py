import json
import unittest

from experiments.bandit import evaluate, generate_dataset, load_dataset, run, simulate_scenario, train
from lab.bandit import ARMS, PROFILE_BASELINE, ContextualBandit
from lab.contract import CATALOG, CONTROL
from lab.session import Session, catalog


class FixedBandit:
    def __init__(self, arm):
        self.arm = arm
        self.updates = []

    def choose(self, _profile):
        return self.arm

    def update(self, profile, arm, reward):
        self.updates.append((profile, arm, reward))


class ContextualBanditTests(unittest.TestCase):
    def test_synthetic_dataset_has_profiles_actions_and_logged_propensities(self):
        rows = generate_dataset(episodes_per_profile=120, seed=11)
        self.assertEqual(len(rows), 3 * 120)
        for row in rows:
            self.assertAlmostEqual(float(row["propensity"]), 1 / len(ARMS), places=6)
        self.assertEqual({row["profile"] for row in rows}, set(PROFILE_BASELINE))
        self.assertEqual({row["arm"] for row in rows}, set(ARMS))
        self.assertTrue(all(json.loads(row["features"]) for row in rows))

    def test_training_learns_profile_specific_exhibits_on_holdout_seeds(self):
        rows = generate_dataset(episodes_per_profile=180, seed=23)
        model = train(rows)
        for profile, expected in PROFILE_BASELINE.items():
            self.assertEqual(model.choose(profile, explore=False), expected)
        comparison = evaluate(model, episodes_per_profile=20, seed=900)
        self.assertGreater(comparison["policies"]["bandit_appris"]["engagement_rate"],
                           comparison["policies"]["fixed_inventaire"]["engagement_rate"])

    def test_committed_dataset_can_train_the_runtime_model(self):
        from pathlib import Path
        dataset = Path(__file__).parents[1] / "experiments" / "data" / "bandit_feedback.csv"
        rows = load_dataset(dataset)
        self.assertEqual(len(rows), 720)
        model = train(rows)
        for profile, expected in PROFILE_BASELINE.items():
            self.assertEqual(model.choose(profile, explore=False), expected)

    def test_archive_and_console_scenarios_reach_only_the_clone(self):
        credentials = simulate_scenario("credentials", "archives", seed=1)
        control = simulate_scenario("control", "console", seed=2)
        self.assertEqual((credentials["profile"], credentials["arm"]),
                         ("credentials", "archives"))
        self.assertEqual((control["profile"], control["arm"]), ("control", "console"))
        self.assertTrue(all(item["effect"] != "denied" for item in control["actions"]))
        self.assertEqual(control["clone_commands"], [{"action": "SHUTDOWN"}, {"action": "SHUTDOWN"}])

    def test_runtime_feedback_updates_after_the_catalog_is_exposed(self):
        bandit = FixedBandit("console")
        session = Session(bandit)
        session.observe("subscribe", CATALOG)
        switch = session.observe("publish", CONTROL, b'{"action":"SHUTDOWN"}',
                                 send_clone=lambda _command: True)
        self.assertEqual((switch.profile, switch.route, switch.lure), ("control", "clone", "console"))
        session.expose_lure()  # gateway has sent the selected catalog to this MQTT subscription
        session.observe("publish", CONTROL, b'{"action":"SHUTDOWN"}',
                        send_clone=lambda _command: True)
        session.observe("publish", CONTROL, b'{"action":"SHUTDOWN"}',
                        send_clone=lambda _command: True)
        finished = session.observe("disconnect")
        self.assertEqual(finished.bandit_feedback,
                         {"profile": "control", "arm": "console", "followups": 2, "reward": 1})
        self.assertEqual(bandit.updates, [("control", "console", 1)])

    def test_catalog_arm_selects_the_content_but_never_changes_the_route(self):
        self.assertEqual(json.loads(catalog("recon", "clone", "archives"))["service"],
                         "Archives de maintenance")
        self.assertEqual(json.loads(catalog("credentials", "clone", "console"))["service"],
                         "Console de conduite")
        self.assertNotIn("service", json.loads(catalog("control", "real", "console")))

    def test_build_training_and_evaluation_outputs_model_and_examples(self):
        result = run(episodes_per_profile=60, evaluation_per_profile=10, seed=6)
        self.assertEqual(result["dataset"]["rows"], 3 * 60)
        self.assertEqual({item["opening_profile"] for item in result["examples"]},
                         {"credentials", "control"})
        self.assertEqual(result["scope"].startswith("Simulation locale"), True)

    def test_missing_model_uses_uninformative_priors(self):
        model = ContextualBandit(seed=4)
        self.assertEqual(model.mean("control", "console"), 0.5)


if __name__ == "__main__":
    unittest.main()
