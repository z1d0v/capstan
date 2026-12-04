"""Velocity estimation and fling physics for pointer scrolling."""
from __future__ import annotations

import math
import unittest

from capstan_ui.scroll import (
    DECEL_PER_MS,
    MAX_SPEED_PX_MS,
    MIN_FLING_PX_MS,
    PointerScroll,
    cap_speed,
    clamp_pos,
    estimate_velocity,
    fling_step,
)


class VelocityTests(unittest.TestCase):
    def test_two_samples_in_the_window(self):
        # 70 px in 70 ms -> 1 px/ms
        samples = [(1.000, 100.0), (1.070, 170.0)]
        self.assertAlmostEqual(estimate_velocity(samples, now=1.070), 1.0, places=4)

    def test_uses_only_the_last_70ms(self):
        # A slow start, then a fast flick in the last 70 ms.
        samples = [
            (0.000, 0.0),
            (0.400, 20.0),
            (0.500, 20.0),
            (0.570, 90.0),
        ]
        v = estimate_velocity(samples, now=0.570)
        self.assertAlmostEqual(v, 1.0, places=3)  # 70 px / 70 ms

    def test_stale_finger_is_zero(self):
        samples = [(1.000, 0.0), (1.050, 80.0)]
        self.assertEqual(estimate_velocity(samples, now=1.200), 0.0)

    def test_single_sample_is_zero(self):
        self.assertEqual(estimate_velocity([(1.0, 10.0)], now=1.0), 0.0)
        self.assertEqual(estimate_velocity([], now=1.0), 0.0)

    def test_negative_direction(self):
        samples = [(1.000, 200.0), (1.050, 100.0)]
        self.assertAlmostEqual(estimate_velocity(samples, now=1.050), -2.0, places=4)


class FlingPhysicsTests(unittest.TestCase):
    def test_exponential_decay_matches_integral(self):
        pos, vel, done = fling_step(0.0, 2.0, 16.0, 0.0, 10_000.0)
        expected_vel = 2.0 * (DECEL_PER_MS ** 16)
        log_r = math.log(DECEL_PER_MS)
        expected_pos = 2.0 * (math.exp(log_r * 16.0) - 1.0) / log_r
        self.assertAlmostEqual(vel, expected_vel, places=9)
        self.assertAlmostEqual(pos, expected_pos, places=9)
        self.assertFalse(done)

    def test_stop_speed_ends_the_fling(self):
        pos, vel, done = fling_step(10.0, 0.01, 16.0, 0.0, 100.0)
        self.assertEqual(pos, 10.0)
        self.assertEqual(vel, 0.0)
        self.assertTrue(done)

    def test_overscroll_clamp_zeros_velocity(self):
        pos, vel, done = fling_step(95.0, 5.0, 16.0, 0.0, 100.0)
        self.assertEqual(pos, 100.0)
        self.assertEqual(vel, 0.0)
        self.assertTrue(done)
        pos, vel, done = fling_step(5.0, -5.0, 16.0, 0.0, 100.0)
        self.assertEqual(pos, 0.0)
        self.assertEqual(vel, 0.0)
        self.assertTrue(done)

    def test_long_coast_slows_monotonically(self):
        pos, vel = 0.0, 3.0
        last = vel
        for _ in range(80):
            pos, vel, done = fling_step(pos, vel, 16.0, 0.0, 100_000.0)
            self.assertLess(abs(vel), abs(last) + 1e-12)
            last = vel
            if done:
                break
        self.assertGreater(pos, 0.0)

    def test_cap_speed(self):
        self.assertEqual(cap_speed(99.0), MAX_SPEED_PX_MS)
        self.assertEqual(cap_speed(-99.0), -MAX_SPEED_PX_MS)
        self.assertEqual(cap_speed(1.5), 1.5)


class PointerScrollTests(unittest.TestCase):
    def setUp(self):
        self.t = 0.0
        self.axis = PointerScroll(
            get_range=lambda: (0.0, 1000.0),
            sign=-1.0,
            clock=lambda: self.t,
        )

    def test_drag_is_one_to_one_and_clamped(self):
        self.axis.press(400.0, 100.0, t=0.0)
        # Finger down 50 px, sign=-1 -> scroll decreases by 50.
        self.assertEqual(self.axis.move(450.0, t=0.02), 50.0)
        # Past the top.
        self.assertEqual(self.axis.move(800.0, t=0.04), 0.0)

    def test_flick_starts_fling_and_coasts(self):
        self.t = 1.0
        self.axis.press(500.0, 200.0, t=self.t)
        self.t = 1.02
        self.axis.move(480.0, t=self.t)  # finger up 20 px -> scroll +20
        self.t = 1.05
        self.axis.move(430.0, t=self.t)  # +70 in 50 ms from origin = 1.4 px/ms
        self.t = 1.05
        self.axis.release(430.0, t=self.t)
        self.assertTrue(self.axis.flinging)
        self.assertGreater(self.axis.vel, MIN_FLING_PX_MS)
        start = self.axis.pos
        self.t = 1.066
        self.assertTrue(self.axis.advance(self.t))
        self.assertGreater(self.axis.pos, start)

    def test_paused_finger_does_not_fling(self):
        self.t = 1.0
        self.axis.press(500.0, 200.0, t=self.t)
        self.t = 1.04
        self.axis.move(400.0, t=self.t)
        self.t = 1.20  # held still well past STALE_MS
        self.axis.release(400.0, t=self.t)
        self.assertFalse(self.axis.flinging)
        self.assertEqual(self.axis.vel, 0.0)

    def test_press_cancels_fling(self):
        self.t = 1.0
        self.axis.press(500.0, 200.0, t=self.t)
        self.t = 1.05
        self.axis.move(400.0, t=self.t)
        self.axis.release(400.0, t=self.t)
        self.assertTrue(self.axis.flinging)
        self.t = 1.10
        self.axis.press(400.0, self.axis.pos, t=self.t)
        self.assertFalse(self.axis.flinging)
        self.assertEqual(self.axis.vel, 0.0)

    def test_clamp_helper(self):
        self.assertEqual(clamp_pos(-5, 0, 10), 0)
        self.assertEqual(clamp_pos(15, 0, 10), 10)
        self.assertEqual(clamp_pos(3, 0, 10), 3)


if __name__ == "__main__":
    unittest.main()
