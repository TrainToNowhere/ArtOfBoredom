import unittest

from telemetry.sessions import session_minutes


class SessionMinutesTest(unittest.TestCase):
    def test_sessions_are_summed_per_kiosk(self) -> None:
        lines = [
            "2025-03-14 07:58:40 K-07 START",
            "2025-03-14 08:01:12 K-07 STOP",
            "2025-03-14 08:03:05 K-12 START",
            "2025-03-14 08:03:59 K-07 START",
            "2025-03-14 08:06:30 K-12 STOP",
            "2025-03-14 08:07:02 K-07 STOP",
        ]
        self.assertEqual(session_minutes(lines), {"K-07": 5, "K-12": 3})

    def test_night_maintenance_session_at_the_station(self) -> None:
        lines = ["2025-03-30 01:30:00 K-01 START", "2025-03-30 03:30:00 K-01 STOP"]
        self.assertEqual(session_minutes(lines), {"K-01": 60})


if __name__ == "__main__":
    unittest.main()
