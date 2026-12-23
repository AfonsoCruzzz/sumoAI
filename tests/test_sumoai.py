# tests/test_sumoai.py
"""Testes unitários para as funções puras e lógicas centrais do sumoAI.

Corre com:
    python3 -m unittest discover -s tests -v
ou:
    pytest -v
"""
import os
import sys
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from agents.disruption_agent import _FallbackOnlineRegressor, extract_features
from agents.signal_agent import STATE_GREEN, STATE_RED, SignalAgent
from agents.vehicle_agent import compute_stopping_distance, compute_target_speed
from config import OUTPUT_DIR
from sumo_utils import get_direction_from_coords, get_opposites, get_turn_type


class TestVehicleGLOSA(unittest.TestCase):
    def test_physical_stopping_distance(self):
        self.assertEqual(compute_stopping_distance(5.0, comfort_decel=3.0), 15.0)
        self.assertAlmostEqual(compute_stopping_distance(12.0, comfort_decel=3.0), 24.0)

    def test_dilemma_zone_yellow_close(self):
        # A 12 m/s, d_stop = 24m -> a 20m em amarelo deve limpar o cruzamento (-1.0)
        self.assertEqual(compute_target_speed("y", dist=20.0, current_speed=12.0), -1.0)
        self.assertEqual(compute_target_speed("Y", dist=14.9, current_speed=11.0), -1.0)

    def test_glosa_red_far_slows_down(self):
        self.assertEqual(compute_target_speed("r", dist=70.0, current_speed=12.0), 8.0)
        mid = compute_target_speed("y", dist=40.0, current_speed=12.0)
        self.assertGreater(mid, 4.5)
        self.assertLess(mid, 8.0)

    def test_glosa_red_far_already_slow(self):
        self.assertEqual(compute_target_speed("r", dist=60.0, current_speed=4.0), -1.0)

    def test_green_returns_control_to_sumo(self):
        self.assertEqual(compute_target_speed("G", dist=40.0, current_speed=13.0), -1.0)


class TestSignalAgentScoring(unittest.TestCase):
    def _make_agent(self):
        return SignalAgent(
            jid="e1_n11@localhost",
            password="1234",
            tls_id="n11",
            edge_id="e1",
            indexes=[0, 1],
            partner_jid=None,
            neighbors_jids=[],
            direction="N",
            turn_types={0: "straight", 1: "left"},
            downstream_jids=["e2_n12@localhost"],
        )

    def test_emergency_priority_dominates(self):
        ag = self._make_agent()
        ag.has_emergency = True
        ag.emergency_dist = 80.0
        self.assertAlmostEqual(ag.calculate_local_score(), 10080.0)

    def test_green_wave_priority(self):
        ag = self._make_agent()
        ag.green_wave_until = time.time() + 5.0
        self.assertEqual(ag.calculate_local_score(), 8500.0)

    def test_anti_starvation_aging_boost(self):
        ag = self._make_agent()
        ag.state = STATE_RED
        ag.n = 2
        ag.wt = 1.0
        ag.p = 0.5
        ag.red_since = time.time() - 25.0  # muito tempo em vermelho
        aged_score = ag.calculate_local_score()

        ag.red_since = time.time()
        fresh_score = ag.calculate_local_score()
        self.assertGreater(aged_score, fresh_score)

    def test_max_green_decay(self):
        ag = self._make_agent()
        ag.state = STATE_GREEN
        ag.n = 4
        ag.wt = 2.0
        ag.start_time_green = time.time() - 5.0
        normal_score = ag.calculate_local_score()

        ag.start_time_green = time.time() - 35.0
        decayed_score = ag.calculate_local_score()
        self.assertAlmostEqual(decayed_score, normal_score * 0.5, delta=0.01)


class TestDisruptionML(unittest.TestCase):
    def test_extract_features_clamped(self):
        feats = extract_features({"n": 999, "p": -5}, auction_risk=150, is_peak=True)
        self.assertEqual(feats, [200.0, 0.0, 100.0, 1.0])

    def test_fallback_regressor_learns(self):
        reg = _FallbackOnlineRegressor(n_features=4, lr=0.005)
        for _ in range(40):
            reg.partial_fit([[1, 0.5, 0, 0], [5, 3.0, 10, 1]], [2.0, 20.0])
        p_low, p_high = reg.predict([[1, 0.5, 0, 0], [5, 3.0, 10, 1]])
        self.assertGreater(p_high, p_low)


class TestSumoUtils(unittest.TestCase):
    def test_directions_and_opposites(self):
        self.assertEqual(get_direction_from_coords(0, 0, 0, 100), "S")
        self.assertEqual(get_direction_from_coords(0, 0, 100, 0), "W")
        self.assertEqual(get_opposites("N"), "S")
        self.assertEqual(get_opposites("E"), "W")

    def test_turn_type_straight_left_right(self):
        self.assertEqual(get_turn_type([(0, 0), (10, 0)], [(10, 0), (20, 0)]), "straight")
        self.assertEqual(get_turn_type([(0, 0), (10, 0)], [(10, 0), (10, 10)]), "left")
        self.assertEqual(get_turn_type([(0, 0), (10, 0)], [(10, 0), (10, -10)]), "right")

    def test_output_dir_configured(self):
        self.assertTrue(OUTPUT_DIR.endswith("outputs") or len(OUTPUT_DIR) > 0)


class TestEarlyStoppingTrainer(unittest.TestCase):
    def test_early_stopping_returns_optimal_round_and_means(self):
        from train_model import train_with_early_stopping

        report = train_with_early_stopping(max_rounds=40, patience=5, seed=42, save_artifacts=False)
        self.assertGreaterEqual(report["best_round"], 1)
        self.assertLessEqual(report["best_round"], report["total_rounds"])
        self.assertEqual(len(report["history"]), report["total_rounds"])
        self.assertGreater(report["avg_val_mae"], 0.0)
        self.assertGreater(report["avg_val_rmse"], 0.0)
        self.assertLessEqual(report["best_val_mae"], report["avg_val_mae"] + 1e-6)


if __name__ == "__main__":
    unittest.main()
