import json
import os
import re
import shlex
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


def make_workspace(root: Path, package="demo", node="talker") -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "workspace.blood").write_text(
        f'Workspace {{ members: ["{package}"] }}\n'
    )
    pkg = root / package
    (pkg / "src").mkdir(parents=True)
    (pkg / "messages").mkdir()
    (pkg / "package.blood").write_text(
        f'Package {{\n    name: "{package}"\n    src: "."\n}}\n'
    )
    (pkg / "messages" / "Ping.pulse").write_text("u64 seq\nstring data\n")
    (pkg / "src" / f"{node}.blood").write_text(
        f"namespace {package}.{node}\n\npub fn main() -> i32 {{\n    0\n}}\n"
    )


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)
        make_workspace(self.ws)

    def tearDown(self):
        self.tmp.cleanup()

    def shell_env(self, **extra):
        env = os.environ.copy()
        if hasattr(self, "runtime"):
            env["XDG_RUNTIME_DIR"] = str(self.runtime)
        env["PATH"] = f"{Path(FLESH).resolve().parent}:{env.get('PATH', '')}"
        env.update(extra)
        return env

    def run_shell(self, script, cwd=None, env=None):
        full_env = self.shell_env()
        if env:
            full_env.update(env)
        return subprocess.run(
            ["bash", "-c", script],
            cwd=cwd,
            env=full_env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=30,
        )

    def test_workspace_commands_are_per_shell(self):
        self.runtime = self.ws / "runtime"
        ws_b = Path(tempfile.mkdtemp(prefix="flesh-ws-b-"))
        self.addCleanup(shutil.rmtree, ws_b, True)
        make_workspace(ws_b, "other", "listener")
        q = shlex.quote
        shell_a = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(self.ws))} >/dev/null
            {q(FLESH)} workspace add {q(str(ws_b))} >/dev/null
            {q(FLESH)} workspace list
        """
        out_a = self.run_shell(shell_a, cwd="/tmp")
        self.assertEqual(out_a.returncode, 0, out_a.stderr)
        self.assertIn(str(ws_b.resolve()), out_a.stdout)
        self.assertIn(str(self.ws.resolve()), out_a.stdout)
        self.assertLess(
            out_a.stdout.index(str(ws_b.resolve())),
            out_a.stdout.index(str(self.ws.resolve())),
        )
        shell_b = f"{q(FLESH)} workspace list"
        out_b = self.run_shell(shell_b, cwd="/tmp")
        self.assertEqual(out_b.returncode, 0, out_b.stderr)
        self.assertIn("No active workspaces", out_b.stdout)
        self.assertNotIn(str(ws_b.resolve()), out_b.stdout)
        shell_remove = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(self.ws))} >/dev/null
            {q(FLESH)} workspace add {q(str(ws_b))} >/dev/null
            {q(FLESH)} workspace remove {q(str(self.ws))} >/dev/null
            {q(FLESH)} workspace list
        """
        out_remove = self.run_shell(shell_remove, cwd="/tmp")
        self.assertEqual(out_remove.returncode, 0, out_remove.stderr)
        self.assertIn(str(ws_b.resolve()), out_remove.stdout)
        self.assertNotIn(str(self.ws.resolve()), out_remove.stdout)
        shell_clear = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(self.ws))} >/dev/null
            {q(FLESH)} workspace clear >/dev/null
            {q(FLESH)} workspace list
        """
        out_clear = self.run_shell(shell_clear, cwd="/tmp")
        self.assertEqual(out_clear.returncode, 0, out_clear.stderr)
        self.assertIn("No active workspaces", out_clear.stdout)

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
        scripts = {}
        for shell, marker in expected.items():
            out = run_cli(["completion", shell])
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn(marker, out.stdout)
            scripts[shell] = out.stdout
        self.assertIn("compopt -o nospace", scripts["bash"])
        self.assertIn("compadd -S ''", scripts["zsh"])
        self.assertNotIn("_describe", scripts["zsh"])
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

    def test_run_searches_active_workspaces_in_priority_order(self):
        self.runtime = self.ws / "runtime"
        ws_b = Path(tempfile.mkdtemp(prefix="flesh-ws-b-"))
        self.addCleanup(shutil.rmtree, ws_b, True)
        make_workspace(ws_b, "other", "listener")
        bin_dir = self.ws / "bin"
        bin_dir.mkdir()
        fake_blood = bin_dir / "blood"
        fake_blood.write_text(
            "#!/usr/bin/env python3\n"
            "import json, os, sys\n"
            'with open(os.environ["FAKE_BLOOD_LOG"], "a", encoding="utf-8") as f:\n'
            '    f.write(json.dumps({"cwd": os.getcwd(), "args": sys.argv[1:]}) + "\\n")\n'
        )
        fake_blood.chmod(0o755)
        log = self.ws / "blood.log"
        q = shlex.quote
        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(self.ws))} >/dev/null
            {q(FLESH)} workspace add {q(str(ws_b))} >/dev/null
            cd /tmp
            {q(FLESH)} run demo talker
            {q(FLESH)} run other listener
        """
        out = self.run_shell(
            script,
            cwd="/tmp",
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
            },
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        calls = [json.loads(line) for line in log.read_text().splitlines()]
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["cwd"], str(self.ws.resolve()))
        self.assertEqual(calls[0]["args"], ["run", "demo.talker.main"])
        self.assertEqual(calls[1]["cwd"], str(ws_b.resolve()))
        self.assertEqual(calls[1]["args"], ["run", "other.listener.main"])

    def test_workspace_add_resolves_subdirs_and_validates(self):
        self.runtime = self.ws / "runtime"
        ws_b = Path(tempfile.mkdtemp(prefix="flesh-ws-b-"))
        self.addCleanup(shutil.rmtree, ws_b, True)
        make_workspace(ws_b, "other", "listener")
        plain = Path(tempfile.mkdtemp(prefix="flesh-plain-"))
        self.addCleanup(shutil.rmtree, plain, True)
        q = shlex.quote
        script = f"""
            set -eu
            cd {q(str(self.ws / "demo"))}
            {q(FLESH)} workspace add . >/dev/null
            {q(FLESH)} workspace add {q(str(ws_b))} >/dev/null
            {q(FLESH)} workspace add {q(str(self.ws))} >/dev/null
            {q(FLESH)} workspace list
        """
        out = self.run_shell(script, cwd=self.ws)
        self.assertEqual(out.returncode, 0, out.stderr)
        root = str(self.ws.resolve())
        self.assertEqual(out.stdout.count(root), 1)
        self.assertNotIn(f"{root}/demo", out.stdout)
        self.assertLess(out.stdout.index(root), out.stdout.index(str(ws_b.resolve())))
        bad = self.run_shell(
            f"{q(FLESH)} workspace add {q(str(plain))}",
            cwd="/tmp",
        )
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("not a Flesh workspace", bad.stderr)
        missing = self.run_shell(
            f"{q(FLESH)} workspace add {q(str(plain / 'missing'))}",
            cwd="/tmp",
        )
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("directory not found", missing.stderr)

    def test_run_package_priority_matches_workspace_order(self):
        self.runtime = self.ws / "runtime"
        ws_b = Path(tempfile.mkdtemp(prefix="flesh-ws-b-"))
        self.addCleanup(shutil.rmtree, ws_b, True)
        make_workspace(ws_b, "demo", "solo")
        bin_dir = self.ws / "bin"
        bin_dir.mkdir()
        fake_blood = bin_dir / "blood"
        fake_blood.write_text(
            "#!/usr/bin/env python3\n"
            "import json, os, sys\n"
            'with open(os.environ["FAKE_BLOOD_LOG"], "a", encoding="utf-8") as f:\n'
            '    f.write(json.dumps({"cwd": os.getcwd(), "args": sys.argv[1:]}) + "\\n")\n'
        )
        fake_blood.chmod(0o755)
        log = self.ws / "blood.log"
        q = shlex.quote
        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(self.ws))} >/dev/null
            {q(FLESH)} workspace add {q(str(ws_b))} >/dev/null
            cd /tmp
            {q(FLESH)} run demo solo
            {q(FLESH)} workspace add {q(str(self.ws))} >/dev/null
            {q(FLESH)} run demo talker
            if {q(FLESH)} run demo solo 2>{q(str(self.ws / "err.txt"))}; then exit 1; fi
        """
        out = self.run_shell(
            script,
            cwd="/tmp",
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
            },
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        calls = [json.loads(line) for line in log.read_text().splitlines()]
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["cwd"], str(ws_b.resolve()))
        self.assertEqual(calls[0]["args"], ["run", "demo.solo.main"])
        self.assertEqual(calls[1]["cwd"], str(self.ws.resolve()))
        self.assertEqual(calls[1]["args"], ["run", "demo.talker.main"])
        err = (self.ws / "err.txt").read_text()
        self.assertIn("node 'solo' not found in package 'demo'", err)
        self.assertIn("available: talker", err)

    def test_completion_uses_active_workspaces(self):
        self.runtime = self.ws / "runtime"
        ws_b = Path(tempfile.mkdtemp(prefix="flesh-ws-b-"))
        self.addCleanup(shutil.rmtree, ws_b, True)
        make_workspace(ws_b, "other", "listener")
        q = shlex.quote
        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(self.ws))} >/dev/null
            {q(FLESH)} workspace add {q(str(ws_b))} >/dev/null
            cd /tmp
            echo '==top=='
            {q(FLESH)} __complete ""
            echo '==pkgs=='
            {q(FLESH)} __complete run ""
            echo '==demo=='
            {q(FLESH)} __complete run demo ""
            echo '==other=='
            {q(FLESH)} __complete run other ""
        """
        out = self.run_shell(script, cwd="/tmp")
        self.assertEqual(out.returncode, 0, out.stderr)

        def section(name):
            body = out.stdout.split(f"=={name}==\n", 1)[1]
            return body.split("==", 1)[0].splitlines()

        top = section("top")
        self.assertIn("workspace", top)
        pkgs = section("pkgs")
        self.assertIn("demo", pkgs)
        self.assertIn("other", pkgs)
        self.assertIn("talker", section("demo"))
        self.assertIn("listener", section("other"))

    def test_completion_workspace_subcommands(self):
        self.runtime = self.ws / "runtime"
        q = shlex.quote
        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(self.ws))} >/dev/null
            echo '==subs=='
            {q(FLESH)} __complete workspace ""
            echo '==remove=='
            {q(FLESH)} __complete workspace remove ""
        """
        out = self.run_shell(script, cwd="/tmp")
        self.assertEqual(out.returncode, 0, out.stderr)
        subs = out.stdout.split("==subs==\n", 1)[1].split("==", 1)[0].splitlines()
        for expected in ("add", "list", "remove", "clear"):
            self.assertIn(expected, subs)
        remove = out.stdout.split("==remove==\n", 1)[1].splitlines()
        self.assertIn(str(self.ws.resolve()), remove)

    def test_workspace_lookup_for_list_pulse_topic_and_completion(self):
        self.runtime = self.ws / "runtime"
        ws_b = Path(tempfile.mkdtemp(prefix="flesh-ws-b-"))
        self.addCleanup(shutil.rmtree, ws_b, True)
        make_workspace(ws_b, "other", "listener")
        demo_src = self.ws / "demo" / "src" / "talker.blood"
        demo_src.write_text(
            demo_src.read_text()
            + '\nfn bindings() {\n'
            + '    let node = flesh.Node.open("talker")\n'
            + '    let pub = node.advertise<demo.Ping>("cmd", flesh.Lane.Critical)\n'
            + '}\n'
        )
        other_src = ws_b / "other" / "src" / "listener.blood"
        other_src.write_text(
            other_src.read_text()
            + '\nfn bindings() {\n'
            + '    let node = flesh.Node.open("listener")\n'
            + '    let sub = node.subscribe<other.Ping>("chat", flesh.Lane.BestEffort)\n'
            + '}\n'
        )
        q = shlex.quote
        script = f"""
            set -eu
            cd /tmp
            {q(FLESH)} workspace add {q(str(self.ws))} >/dev/null
            {q(FLESH)} workspace add {q(str(ws_b))} >/dev/null
            echo '==list=='
            {q(FLESH)} list
            echo '==pulse-list=='
            {q(FLESH)} pulse list
            echo '==pulse-show=='
            {q(FLESH)} pulse show demo.Ping
            echo '==topic-cmd=='
            {q(FLESH)} topic info cmd --timeout-ms 1
            echo '==topic-chat=='
            {q(FLESH)} topic info chat --timeout-ms 1
            echo '==comp-pulses=='
            {q(FLESH)} __complete pulse show ""
            echo '==comp-topics=='
            {q(FLESH)} __complete topic pub ""
            echo '==comp-pub-pulses=='
            {q(FLESH)} __complete topic pub cmd ""
        """
        out = self.run_shell(script, cwd="/tmp")
        self.assertEqual(out.returncode, 0, out.stderr)

        def section(name):
            body = out.stdout.split(f"=={name}==\n", 1)[1]
            return body.split("==", 1)[0]

        listed = section("list")
        self.assertIn("demo", listed)
        self.assertIn("other", listed)
        pulse_list = section("pulse-list")
        self.assertIn("demo.Ping", pulse_list)
        self.assertIn("other.Ping", pulse_list)
        self.assertIn("Pulse demo.Ping", section("pulse-show"))
        cmd_info = section("topic-cmd")
        self.assertIn("Topic cmd", cmd_info)
        self.assertIn("demo.Ping", cmd_info)
        chat_info = section("topic-chat")
        self.assertIn("Topic chat", chat_info)
        self.assertIn("other.Ping", chat_info)
        comp_pulses = section("comp-pulses")
        self.assertIn("demo.Ping", comp_pulses)
        self.assertIn("other.Ping", comp_pulses)
        comp_topics = section("comp-topics")
        self.assertIn("cmd", comp_topics)
        self.assertIn("chat", comp_topics)
        comp_pub = section("comp-pub-pulses")
        self.assertIn("demo.Ping", comp_pub)

    def test_workspace_completion_works_through_command_substitution(self):
        self.runtime = self.ws / "runtime"
        completion = self.ws / "completion.bash"
        q = shlex.quote
        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(self.ws))} >/dev/null
            {q(FLESH)} completion bash > {q(str(completion))}
            source {q(str(completion))}
            out="$({q(FLESH)} __complete run "" 2>/dev/null)"
            printf 'DIRECT\n%s\n' "$out"
            echo FUNC
            COMP_WORDS=(flesh run "")
            COMP_CWORD=2
            _flesh_complete || true
            printf '%s\n' "${{COMPREPLY[@]}}"
        """
        out = self.run_shell(script, cwd="/tmp")
        self.assertEqual(out.returncode, 0, out.stderr)
        direct = out.stdout.split("DIRECT\n", 1)[1].split("FUNC", 1)[0]
        func = out.stdout.split("FUNC\n", 1)[1]
        self.assertIn("demo", direct.splitlines())
        self.assertIn("demo", func.splitlines())

    def test_workspace_reads_legacy_per_pid_state_file(self):
        self.runtime = self.ws / "runtime"
        q = shlex.quote
        script = f"""
            set -eu
            mkdir -p "$XDG_RUNTIME_DIR/flesh-workspaces"
            ticks=$(sed 's/.*) //' /proc/$$/stat | awk '{{print $20}}')
            printf 'starttime %s\n%s\n' "$ticks" {q(str(self.ws.resolve()))} > "$XDG_RUNTIME_DIR/flesh-workspaces/$$"
            {q(FLESH)} workspace list
            {q(FLESH)} __complete run ""
        """
        out = self.run_shell(script, cwd="/tmp")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn(str(self.ws.resolve()), out.stdout)
        self.assertIn("demo", out.stdout.splitlines())

    def test_directory_completion_candidates(self):
        root = Path(tempfile.mkdtemp(prefix="flesh-dirs-"))
        self.addCleanup(shutil.rmtree, root, True)
        (root / "alpha" / "nested").mkdir(parents=True)
        (root / "beta").mkdir()
        (root / ".hidden").mkdir()
        (root / "file.txt").write_text("x")

        def candidates(args, cwd=root):
            out = run_cli(["__complete", *args], cwd=cwd)
            self.assertEqual(out.returncode, 0, out.stderr)
            return out.stdout.splitlines()

        all_dirs = ["alpha/", "beta/"]
        for args in (
            ["build", ""],
            ["check", ""],
            ["test", ""],
            ["list", ""],
            ["workspace", "add", ""],
            ["pulse", "list", ""],
            ["pulse", "show", "demo.Ping", ""],
            ["topic", "list", ""],
        ):
            names = candidates(args)
            self.assertIn("alpha/", names, args)
            self.assertIn("beta/", names, args)
            self.assertNotIn("file.txt", names, args)
            self.assertNotIn(".hidden/", names, args)
        self.assertEqual(candidates(["build", "al"]), ["alpha/"])
        self.assertEqual(candidates(["build", "alpha/"]), ["alpha/nested/"])
        self.assertEqual(candidates(["workspace", "add", "alpha/"]), ["alpha/nested/"])
        self.assertEqual(candidates(["build", "./al"]), ["./alpha/"])
        self.assertEqual(candidates(["build", str(root) + "/al"]), [str(root) + "/alpha/"])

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
