#!/usr/bin/env python3
"""Unit tests for DEX product change detection and successful-build baselines."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

import dex_build_plan as planner


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


class BuildPlanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        git(self.root, "init", "-q")
        git(self.root, "config", "user.name", "DEX test")
        git(self.root, "config", "user.email", "dex-test@example.invalid")
        self.write("dex-server/access_manager.py", "server-v1\n")
        self.write("src/client.rs", "client-v1\n")
        self.write("README.md", "docs-v1\n")
        self.commit("initial product snapshot")
        self.baseline_commit = git(self.root, "rev-parse", "HEAD")

    def tearDown(self):
        self.temp.cleanup()

    def write(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)

    def commit(self, message):
        git(self.root, "add", "-A")
        subprocess.run(
            ["git", "-C", str(self.root), "commit", "-qm", message],
            check=True,
        )

    def add_baseline(self, component, run_id="100"):
        config = planner.COMPONENTS[component]
        metadata = {
            "schema": 1,
            "component": component,
            "source_commit": self.baseline_commit,
            "artifact": config["artifact"],
            "run_id": run_id,
            "run_attempt": "1",
        }
        tag = f"{config['tag_prefix']}{run_id}-1"
        git(self.root, "tag", "-a", tag, "-m", json.dumps(metadata), self.baseline_commit)

    def plan(self, force=False):
        return planner.make_plan(
            self.root, "owner/repo", "dex-remote-1.0",
            ".github/workflows/dex-release.yml", "999", force, "",
        )

    def test_missing_baseline_builds_both_components(self):
        plan = self.plan()
        self.assertTrue(plan["components"]["server"]["changed"])
        self.assertTrue(plan["components"]["windows"]["changed"])

    def test_docs_only_commit_does_not_build(self):
        self.add_baseline("server")
        self.add_baseline("windows")
        self.write("README.md", "docs-v2\n")
        self.commit("docs only")
        plan = self.plan()
        self.assertFalse(plan["components"]["server"]["changed"])
        self.assertFalse(plan["components"]["windows"]["changed"])

    def test_server_change_only(self):
        self.add_baseline("server")
        self.add_baseline("windows")
        self.write("dex-server/access_manager.py", "server-v2\n")
        self.commit("server change")
        plan = self.plan()
        self.assertTrue(plan["components"]["server"]["changed"])
        self.assertFalse(plan["components"]["windows"]["changed"])
        self.assertEqual(plan["components"]["server"]["changed_paths"],
                         ["dex-server/access_manager.py"])

    def test_windows_change_only(self):
        self.add_baseline("server")
        self.add_baseline("windows")
        self.write("src/client.rs", "client-v2\n")
        self.commit("windows client change")
        plan = self.plan()
        self.assertFalse(plan["components"]["server"]["changed"])
        self.assertTrue(plan["components"]["windows"]["changed"])
        self.assertEqual(plan["components"]["windows"]["changed_paths"], ["src/client.rs"])

    def test_force_rebuild_builds_both(self):
        self.add_baseline("server")
        self.add_baseline("windows")
        plan = self.plan(force=True)
        self.assertTrue(plan["components"]["server"]["changed"])
        self.assertTrue(plan["components"]["windows"]["changed"])
        self.assertEqual(plan["components"]["server"]["reason"], "forced rebuild requested")

    def test_ci_and_project_logs_are_not_product_inputs(self):
        self.add_baseline("server")
        self.add_baseline("windows")
        self.write("ci/dex_build_plan.py", "planner change\n")
        self.write("ROADMAP.txt", "progress\n")
        self.write("PROJECT_LOG.txt", "log\n")

        self.commit("CI and project notes")
        plan = self.plan()
        self.assertFalse(plan["components"]["server"]["changed"])
        self.assertFalse(plan["components"]["windows"]["changed"])

    def test_server_recipe_change(self):
        self.add_baseline("server")
        self.add_baseline("windows")
        self.write(".github/workflows/dex-release.yml", "workflow changed\n")
        self.commit("change pinned server recipe")
        plan = self.plan()
        self.assertTrue(plan["components"]["server"]["changed"])
        self.assertFalse(plan["components"]["windows"]["changed"])

    def test_non_ancestor_baseline_fails_closed(self):
        self.add_baseline("server")
        self.add_baseline("windows")
        git(self.root, "checkout", "--orphan", "rewritten")
        git(self.root, "rm", "-rf", ".")
        self.write("README.md", "rewritten history\n")
        self.commit("rewritten history")
        plan = self.plan()
        self.assertTrue(plan["components"]["server"]["changed"])
        self.assertTrue(plan["components"]["windows"]["changed"])
        self.assertIn("not available", plan["components"]["server"]["reason"])

    def test_auto_numbering(self):
        self.assertEqual(planner.next_version(["dex-v1.2"]), "1.3.1")
        self.assertEqual(planner.next_version(["dex-v1.3"]), "1.3.1")
        self.assertEqual(planner.next_version(["dex-v1.3.9", "dex-v1.3.10"]), "1.3.11")

    def test_publish_only_changed_components(self):
        self.add_baseline("server")
        self.add_baseline("windows")
        self.write("src/client.rs", "client-v2\n")
        self.commit("windows change")
        plan = self.plan()
        plan["version"] = "1.3"
        plan_file = self.root / "plan.json"
        plan_file.write_text(json.dumps(plan))
        remote = self.root / ".git" / "test-remote.git"
        subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
        git(self.root, "remote", "add", "origin", str(remote))
        git(self.root, "push", "-q", "-u", "origin", "HEAD")
        planner.publish(self.root, plan_file, "skipped", "success", "200", "1")
        tags = git(remote, "tag").splitlines()
        self.assertEqual(tags, ["dex-v1.3", "dex-windows-build-200-1"])
        again = self.plan()
        self.assertFalse(again["components"]["windows"]["changed"])
        self.assertFalse(again["components"]["server"]["changed"])

    def test_publish_refuses_failed_changed_component(self):
        self.add_baseline("server")
        self.add_baseline("windows")
        self.write("dex-server/access_manager.py", "server-v2\n")
        self.commit("server change")
        plan = self.plan()
        plan_file = self.root / "plan.json"
        plan_file.write_text(json.dumps(plan))
        with self.assertRaises(ValueError):
            planner.publish(self.root, plan_file, "failure", "skipped", "201", "1")


if __name__ == "__main__":
    unittest.main()
