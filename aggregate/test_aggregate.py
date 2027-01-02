#!/usr/bin/env python3
"""Unit tests for fleet health checks in aggregate/aggregate.py."""

import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

AGGREGATE_DIR = Path(__file__).resolve().parent
REPO_ROOT = AGGREGATE_DIR.parent
if str(AGGREGATE_DIR) not in sys.path:
    sys.path.insert(0, str(AGGREGATE_DIR))

import aggregate  # noqa: E402


class FleetHealthCheckTests(unittest.TestCase):
    def setUp(self):
        self.now = dt.datetime(2026, 6, 15, 4, 30, tzinfo=dt.timezone.utc)
        self.servers = [
            {"id": "stratum1-a", "label": "Brisbane", "url": "http://a/stats/stats.json"},
            {"id": "stratum1-b", "label": "Toronto", "url": "http://b/stats/stats.json"},
            {"id": "stratum1-c", "label": "Frankfurt", "url": "http://c/stats/stats.json"},
        ]

    def _fresh_payload(self, hours_ago=2):
        ts = self.now - dt.timedelta(hours=hours_ago)
        return {
            "generated": ts.strftime("%Y-%m-%d %H:%M UTC"),
            "data_from": "2026-06-01",
            "data_to": "2026-06-14",
            "min_networks_per_group": 3,
            "daily": [],
        }

    def test_all_servers_healthy_passes(self):
        results = {srv["id"]: self._fresh_payload() for srv in self.servers}
        summary = aggregate.aggregate(self.servers, results, self.now)
        self.assertEqual(aggregate.check_fleet_health(summary, self.servers), [])

    def test_unavailable_server_fails(self):
        results = {
            "stratum1-a": self._fresh_payload(),
            "stratum1-c": self._fresh_payload(),
        }
        summary = aggregate.aggregate(self.servers, results, self.now)
        issues = aggregate.check_fleet_health(summary, self.servers)
        self.assertEqual(issues, ["Toronto: unavailable"])

    def test_stale_server_fails(self):
        results = {
            "stratum1-a": self._fresh_payload(),
            "stratum1-b": self._fresh_payload(),
            "stratum1-c": self._fresh_payload(hours_ago=aggregate.STALE_HOURS + 5),
        }
        summary = aggregate.aggregate(self.servers, results, self.now)
        issues = aggregate.check_fleet_health(summary, self.servers)
        self.assertEqual(len(issues), 1)
        self.assertIn("Frankfurt: stale", issues[0])

    def test_unparseable_generated_timestamp_marked_stale_and_fails(self):
        bad_payload = self._fresh_payload()
        bad_payload["generated"] = "not-a-timestamp"
        results = {
            "stratum1-a": self._fresh_payload(),
            "stratum1-b": bad_payload,
            "stratum1-c": self._fresh_payload(),
        }
        summary = aggregate.aggregate(self.servers, results, self.now)
        issues = aggregate.check_fleet_health(summary, self.servers)
        self.assertEqual(len(issues), 1)
        self.assertIn("Toronto: stale", issues[0])

    def test_missing_inventory_server_fails(self):
        summary = {
            "servers": [
                {"label": "Brisbane", "status": "ok"},
                {"label": "Toronto", "status": "ok"},
            ]
        }
        issues = aggregate.check_fleet_health(summary, self.servers)
        self.assertEqual(issues, ["Frankfurt: missing from stats summary"])

    def test_empty_or_invalid_summary_fails(self):
        self.assertTrue(aggregate.check_fleet_health({}, self.servers))
        self.assertTrue(aggregate.check_fleet_health({"servers": []}, self.servers))

    def test_cli_check_health_exit_codes(self):
        inv_servers = aggregate.servers_from_inventory(REPO_ROOT / "inventory" / "hosts.yml")
        healthy = {
            "servers": [
                {"label": srv["label"], "status": "ok", "generated": "2026-06-15 02:30 UTC"}
                for srv in inv_servers
            ]
        }
        degraded = {
            "servers": [
                {
                    "label": srv["label"],
                    "status": "unavailable" if i == 0 else ("stale" if i == 1 else "ok"),
                    "generated": "" if i == 0 else "2026-06-01 02:30 UTC",
                }
                for i, srv in enumerate(inv_servers)
            ]
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            healthy_path = os.path.join(tmpdir, "healthy.json")
            degraded_path = os.path.join(tmpdir, "degraded.json")
            with open(healthy_path, "w") as f:
                json.dump(healthy, f)
            with open(degraded_path, "w") as f:
                json.dump(degraded, f)

            ok_run = subprocess.run(
                [
                    sys.executable,
                    str(AGGREGATE_DIR / "aggregate.py"),
                    "--inventory",
                    str(REPO_ROOT / "inventory" / "hosts.yml"),
                    "--check-health",
                    healthy_path,
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(ok_run.returncode, 0, ok_run.stderr)
            self.assertIn("fleet healthy", ok_run.stdout)

            bad_run = subprocess.run(
                [
                    sys.executable,
                    str(AGGREGATE_DIR / "aggregate.py"),
                    "--inventory",
                    str(REPO_ROOT / "inventory" / "hosts.yml"),
                    "--check-health",
                    degraded_path,
                ],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(bad_run.returncode, 0)
            self.assertIn(inv_servers[0]["label"] + ": unavailable", bad_run.stderr)
            self.assertIn(inv_servers[1]["label"] + ": stale", bad_run.stderr)


if __name__ == "__main__":
    unittest.main()
