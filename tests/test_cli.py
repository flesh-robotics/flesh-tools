import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path


def find_flesh():
    candidate = os.environ.get("FLESH_BIN")
    if candidate:
        return candidate
    found = shutil.which("flesh")
    if not found:
        raise RuntimeError("flesh binary not found; set FLESH_BIN or add flesh to PATH")
    return found


FLESH = find_flesh()


def run_cli(args, cwd=None, env=None):
    full_env = os.environ.copy()
    if env:
        full_env.update(env)
    return subprocess.run(
        [FLESH, *args],
        cwd=cwd,
        env=full_env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=20,
    )


def make_workspace(root: Path) -> None:
    (root / "workspace.blood").write_text('Workspace { members: ["demo"] }\n')
    pkg = root / "demo"
    (pkg / "src").mkdir(parents=True)
    (pkg / "messages").mkdir()
    (pkg / "package.blood").write_text(
        'Package {\n    name: "demo"\n    src: "."\n}\n'
    )
    (pkg / "messages" / "Ping.pulse").write_text("u64 seq\nstring data\n")
    (pkg / "src" / "talker.blood").write_text(
        "namespace demo.talker\n\npub fn main() -> i32 {\n    0\n}\n"
    )


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)
        make_workspace(self.ws)

    def tearDown(self):
        self.tmp.cleanup()

    def test_version(self):
        for flag in ("--version", "-V", "version"):
            out = run_cli([flag])
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertRegex(out.stdout, r"^flesh \d+\.\d+\.\d+\n$")

    def test_help_hides_completion(self):
        out = run_cli(["--help"])
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("flesh run", out.stderr)
        self.assertNotIn("completion", out.stderr)

    def test_completion_scripts(self):
        expected = {
            "bash": "_flesh_complete",
            "zsh": "#compdef flesh",
            "fish": "complete -c flesh",
        }
        for shell, marker in expected.items():
            out = run_cli(["completion", shell])
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn(marker, out.stdout)
        bad = run_cli(["completion", "tcsh"])
        self.assertEqual(bad.returncode, 2)
        self.assertIn("unknown shell", bad.stderr)

    def test_top_level_completion_candidates(self):
        out = run_cli(["__complete", ""], cwd=self.ws)
        self.assertEqual(out.returncode, 0, out.stderr)
        names = out.stdout.splitlines()
        for expected in ("build", "check", "test", "run", "topic", "node", "version"):
            self.assertIn(expected, names)
        self.assertNotIn("completion", names)

    def test_run_completion(self):
        pkg = run_cli(["__complete", "run", ""], cwd=self.ws)
        self.assertEqual(pkg.returncode, 0, pkg.stderr)
        self.assertIn("demo", pkg.stdout.splitlines())
        node = run_cli(["__complete", "run", "demo", ""], cwd=self.ws)
        self.assertEqual(node.returncode, 0, node.stderr)
        self.assertIn("talker", node.stdout.splitlines())

    def test_node_info_completion_offers_one_entry_per_node(self):
        runtime = self.ws / "runtime"
        runtime.mkdir()
        cache = runtime / "flesh-active-cache"
        cache.write_text(
            f"time {time.monotonic_ns()}\n"
            "node 10380311211895646692 talker\n"
            "node 6497877649603093905 listener\n"
            "node 123456\n"
        )
        out = run_cli(
            ["__complete", "node", "info", ""],
            cwd=self.ws,
            env={"XDG_RUNTIME_DIR": str(runtime)},
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        names = out.stdout.splitlines()
        self.assertIn("talker", names)
        self.assertIn("listener", names)
        self.assertIn("123456", names)
        self.assertNotIn("10380311211895646692", names)
        self.assertNotIn("6497877649603093905", names)

    def test_list_and_pulse_commands(self):
        listed = run_cli(["list", str(self.ws)])
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertIn("demo", listed.stdout)
        self.assertIn("1 package(s)", listed.stdout)

        pulses = run_cli(["pulse", "list", str(self.ws)])
        self.assertEqual(pulses.returncode, 0, pulses.stderr)
        self.assertIn("demo.Ping", pulses.stdout)
        self.assertRegex(pulses.stdout, r"0x[0-9a-f]{16}")
        self.assertIn("Ping.pulse", pulses.stdout)

        shown = run_cli(["pulse", "show", "demo.Ping", str(self.ws)])
        self.assertEqual(shown.returncode, 0, shown.stderr)
        self.assertIn("Pulse demo.Ping", shown.stdout)
        self.assertIn("0x", shown.stdout)

        missing = run_cli(["pulse", "show", "Missing", str(self.ws)])
        self.assertEqual(missing.returncode, 1)
        self.assertIn("pulse not found", missing.stderr)

    def test_unknown_command_and_usage_errors(self):
        bad = run_cli(["not-a-command"])
        self.assertEqual(bad.returncode, 2)
        self.assertIn("unknown command", bad.stderr)

        missing = run_cli(["topic", "info"])
        self.assertEqual(missing.returncode, 2)
        self.assertIn("usage: flesh topic info", missing.stderr)


if __name__ == "__main__":
    unittest.main()
