import json
import os
import re
import shlex
import shutil
import signal
import socket
import struct
import subprocess
import tempfile
import threading
import time
import unittest
import zlib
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
    (pkg / "messages" / "Ping.msg").write_text("u64 seq\nstring data\n")
    (pkg / "src" / f"{node}.blood").write_text(
        f"namespace {package}.{node}\n\npub fn main() -> i32 {{\n    0\n}}\n"
    )


def make_package(
    root: Path,
    name: str,
    deps=(),
    test_deps=(),
    node="main",
    messages=False,
    marker=None,
) -> Path:
    pkg = root / name
    (pkg / "src").mkdir(parents=True, exist_ok=True)
    dep_entries = ", ".join(f'Dep {{ name: "{d}" }}' for d in deps)
    test_entries = ", ".join(f'Dep {{ name: "{d}" }}' for d in test_deps)
    lines = [f'    name: "{name}"', '    src: "."']
    if deps:
        lines.append(f"    deps: [{dep_entries}]")
    if test_deps:
        lines.append(f"    test_deps: [{test_entries}]")
    (pkg / "package.blood").write_text("Package {\n" + "\n".join(lines) + "\n}\n")
    namespace = name if node == "main" else f"{name}.{node}"
    (pkg / "src" / f"{node}.blood").write_text(
        f"namespace {namespace}\n\npub fn main() -> i32 {{\n    0\n}}\n"
    )
    if messages:
        (pkg / "messages").mkdir()
        (pkg / "messages" / "Ping.msg").write_text("u64 seq\n")
    if marker is not None:
        (pkg / "marker.txt").write_text(marker)
    return pkg


def install_fake_blood(root: Path):
    bin_dir = root / "fakebin"
    bin_dir.mkdir()
    log = root / "blood.log"
    script = bin_dir / "blood"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, pathlib, sys\n"
        "args = sys.argv[1:]\n"
        "cwd = os.path.realpath(os.getcwd())\n"
        "ws = None\n"
        "cur = pathlib.Path(cwd)\n"
        "for p in [cur, *cur.parents]:\n"
        "    if (p / 'workspace.blood').exists():\n"
        "        ws = p\n"
        "        break\n"
        "files = []\n"
        "for dirpath, dirnames, filenames in os.walk(cwd):\n"
        "    dirnames[:] = [d for d in dirnames if d != '.git']\n"
        "    for name in filenames:\n"
        "        files.append(os.path.relpath(os.path.join(dirpath, name), cwd))\n"
        "tree = []\n"
        "markers = {}\n"
        "if ws is not None:\n"
        "    for dirpath, dirnames, filenames in os.walk(ws):\n"
        "        dirnames[:] = [d for d in dirnames if d != '.git']\n"
        "        for name in filenames:\n"
        "            full = os.path.join(dirpath, name)\n"
        "            rel = os.path.relpath(full, ws)\n"
        "            tree.append(rel)\n"
        "            if name == 'marker.txt':\n"
        "                markers[rel] = pathlib.Path(full).read_text()\n"
        "package_lock = ''\n"
        "if ws is not None and (ws / 'package.lock').exists():\n"
        "    package_lock = (ws / 'package.lock').read_text()\n"
        "entry = {\n"
        "    'cwd': cwd,\n"
        "    'args': args,\n"
        "    'workspace': (ws / 'workspace.blood').read_text() if ws else '',\n"
        "    'workspace_root': str(ws) if ws else '',\n"
        "    'files': sorted(files),\n"
        "    'tree': sorted(tree),\n"
        "    'markers': markers,\n"
        "    'package_lock': package_lock,\n"
        "}\n"
        "with open(os.environ['FAKE_BLOOD_LOG'], 'a', encoding='utf-8') as f:\n"
        "    f.write(json.dumps(entry) + '\\n')\n"
        "if args and args[0] == 'build' and os.environ.get('FAKE_BLOOD_FAIL_BUILD') == '1':\n"
        "    sys.exit(1)\n"
        "if args and args[0] == 'build' and '-o' in args:\n"
        "    out = args[args.index('-o') + 1]\n"
        "    if not os.path.isabs(out):\n"
        "        out = os.path.join(cwd, out)\n"
        "    os.makedirs(os.path.dirname(out), exist_ok=True)\n"
        "    if os.environ.get('FAKE_BLOOD_EXECUTABLE') == '1':\n"
        "        with open(out, 'w', encoding='utf-8') as f:\n"
        "            f.write('#!/usr/bin/env python3\\n')\n"
        "            f.write('import json, os, sys\\n')\n"
        "            f.write(\"with open(os.environ['FAKE_RUN_LOG'], 'a', encoding='utf-8') as f:\\n\")\n"
        "            f.write('    f.write(json.dumps({\"cwd\": os.getcwd(), \"argv\": sys.argv[1:], \"env\": dict(os.environ)}) + \"\\\\n\")\\n')\n"
        "            f.write(\"sys.exit(3 if os.environ.get('FAKE_RUN_FAIL') == '1' else 0)\\n\")\n"
        "        os.chmod(out, 0o755)\n"
        "    else:\n"
        "        with open(out, 'w', encoding='utf-8') as f:\n"
        "            f.write('fake binary\\n')\n"
    )
    script.chmod(0o755)
    return str(bin_dir), log


def read_blood_log(path: Path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def install_launch_blood(root: Path):
    bin_dir = root / "launchbin"
    bin_dir.mkdir()
    log = root / "launch-blood.log"
    script = bin_dir / "blood"
    script.write_text(
        r'''#!/usr/bin/env python3
import json, os, pathlib, sys
args = sys.argv[1:]
cwd = os.path.realpath(os.getcwd())
ws = None
cur = pathlib.Path(cwd)
for p in [cur, *cur.parents]:
    if (p / "workspace.blood").exists():
        ws = p
        break
entry = {
    "cwd": cwd,
    "args": args,
    "workspace": (ws / "workspace.blood").read_text() if ws else "",
    "workspace_root": str(ws) if ws else "",
}
with open(os.environ["FAKE_BLOOD_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps(entry) + "\n")
if args and args[0] == "build" and "-o" in args:
    symbol = args[1] if len(args) > 1 else ""
    out = args[args.index("-o") + 1]
    if not os.path.isabs(out):
        out = os.path.join(cwd, out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    inner = r"""#!/usr/bin/env python3
import json, os, signal, sys, time

ENTRY = __ENTRY__

def log_event(event, **extra):
    rec = {
        "event": event,
        "entry": ENTRY,
        "time": time.time(),
        "pid": os.getpid(),
        "cwd": os.getcwd(),
        "argv": sys.argv[1:],
        "env": dict(os.environ),
    }
    rec.update(extra)
    path = os.environ.get("FAKE_LAUNCH_LOG")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")

def on_term(signum, frame):
    log_event("term", signal=signum)
    if os.environ.get("FAKE_IGNORE_TERM") == "1":
        return
    raise SystemExit(0)

signal.signal(signal.SIGTERM, on_term)
signal.signal(signal.SIGINT, on_term)
config = {}
cfg_path = os.environ.get("FAKE_LAUNCH_CONFIG")
if cfg_path:
    with open(cfg_path, encoding="utf-8") as f:
        config = json.load(f)
spec = config.get(ENTRY, {})
log_event("start")
if spec.get("lines", True):
    sys.stdout.write("out:" + ENTRY + " tag=" + os.environ.get("NODE_TAG", "") + "\n")
    sys.stdout.flush()
    sys.stderr.write("err:" + ENTRY + " tag=" + os.environ.get("NODE_TAG", "") + "\n")
    sys.stderr.flush()
for line in spec.get("emit", []):
    if line.startswith("err:"):
        sys.stderr.write(line + "\n")
        sys.stderr.flush()
    else:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()
ready_line = spec.get("ready_line")
if ready_line:
    time.sleep(float(spec.get("ready_delay", 0.05)))
    log_event("ready", text=ready_line)
    sys.stdout.write(ready_line + "\n")
    sys.stdout.flush()
delay = float(spec.get("delay", 0.0))
end = time.monotonic() + delay
while time.monotonic() < end:
    time.sleep(min(0.02, max(0.0, end - time.monotonic())))
code = int(spec.get("code", 0))
if os.environ.get("FAKE_RUN_FAIL") == "1":
    code = 3
log_event("exit", code=code)
sys.exit(code)
"""
    with open(out, "w", encoding="utf-8") as f:
        f.write(inner.replace("__ENTRY__", repr(symbol)))
    os.chmod(out, 0o755)
''',
        encoding="utf-8",
    )
    script.chmod(0o755)
    return str(bin_dir), log


def _discovery_str(value: str) -> bytes:
    raw = value.encode("utf-8")
    return struct.pack("<H", len(raw)) + raw


def beacon_packet(robot_id: int, control_port: int = 17000, bulk_port: int = 17001) -> bytes:
    return b"FLBE" + bytes([1, 1]) + struct.pack("<QHH", robot_id, control_port, bulk_port)


def metadata_packet(
    robot_id: int,
    name: str,
    params=(),
    version: int = 2,
    topics=(),
    services=(),
    clients=(),
    activity=(),
    actions=(),
    action_activity=(),
    client_activity=(),
    action_clients=(),
    action_goals=(),
    action_client_activity=(),
    lifecycle: int = 0,
) -> bytes:
    out = b"FLMD" + bytes([version, lifecycle]) + struct.pack("<Q", robot_id)
    out += _discovery_str(name)
    out += struct.pack("<H", len(topics))
    for topic_name, topic_id, lane_tag, schema_id, published, subscribed in topics:
        flags = (1 if published else 0) | (2 if subscribed else 0)
        out += bytes([flags, lane_tag])
        out += struct.pack("<IQ", topic_id, schema_id)
        out += _discovery_str(topic_name)
    if version in (2, 3, 4, 5, 6, 7):
        out += struct.pack("<H", len(params))
        for param_name, type_tag, value in params:
            nb = param_name.encode("utf-8")
            vb = value.encode("utf-8")
            out += struct.pack("<H", len(nb)) + bytes([type_tag]) + struct.pack("<H", len(vb))
            out += nb + vb
    if version in (3, 4, 5, 6, 7):
        out += struct.pack("<H", len(services))
        for service_name, service_id, schema_id, type_name in services:
            nb = service_name.encode("utf-8")
            tb = type_name.encode("utf-8")
            out += struct.pack("<IQHH", service_id, schema_id, len(nb), len(tb))
            out += nb + tb
    if version in (4, 5, 6, 7):
        out += struct.pack("<H", len(clients))
        for client_name, service_id, schema_id, type_name in clients:
            nb = client_name.encode("utf-8")
            tb = type_name.encode("utf-8")
            out += struct.pack("<IQHH", service_id, schema_id, len(nb), len(tb))
            out += nb + tb
        out += struct.pack("<H", len(activity))
        for entry in activity:
            if len(entry) == 5:
                service_id, schema_id, calls, retries, last_client_id = entry
                last_latency_us = 0
                max_latency_us = 0
            else:
                (
                    service_id,
                    schema_id,
                    calls,
                    retries,
                    last_client_id,
                    last_latency_us,
                    max_latency_us,
                ) = entry
            if version >= 5:
                out += struct.pack(
                    "<IQQQQQQ",
                    service_id,
                    schema_id,
                    calls,
                    retries,
                    last_client_id,
                    last_latency_us,
                    max_latency_us,
                )
            else:
                out += struct.pack(
                    "<IQQQQ", service_id, schema_id, calls, retries, last_client_id
                )
    if version in (5, 6, 7):
        out += struct.pack("<H", len(actions))
        for action_name, action_id, schema_id, type_name in actions:
            nb = action_name.encode("utf-8")
            tb = type_name.encode("utf-8")
            out += struct.pack("<IQHH", action_id, schema_id, len(nb), len(tb))
            out += nb + tb
        out += struct.pack("<H", len(action_activity))
        for action_id, schema_id, goals, feedbacks, cancels, last_client_id in action_activity:
            out += struct.pack(
                "<IQQQQQ", action_id, schema_id, goals, feedbacks, cancels, last_client_id
            )
        out += struct.pack("<H", len(client_activity))
        for (
            service_id,
            schema_id,
            attempts,
            successes,
            failures,
            timeouts,
            inflight,
        ) in client_activity:
            out += struct.pack(
                "<IQQQQQQ",
                service_id,
                schema_id,
                attempts,
                successes,
                failures,
                timeouts,
                inflight,
            )
    if version in (6, 7):
        out += struct.pack("<H", len(action_clients))
        for action_name, action_id, schema_id, type_name in action_clients:
            nb = action_name.encode("utf-8")
            tb = type_name.encode("utf-8")
            out += struct.pack("<IQHH", action_id, schema_id, len(nb), len(tb))
            out += nb + tb
    if version == 7:
        out += struct.pack("<H", len(action_goals))
        for action_id, schema_id, goal_id, client_id, status_tag, age_ms in action_goals:
            out += struct.pack("<IQQQBQ", action_id, schema_id, goal_id, client_id, status_tag, age_ms)
        out += struct.pack("<H", len(action_client_activity))
        for (
            action_id,
            schema_id,
            attempts,
            successes,
            failures,
            timeouts,
            inflight,
            last_latency_us,
            max_latency_us,
        ) in action_client_activity:
            out += struct.pack(
                "<IQQQQQQQQ",
                action_id,
                schema_id,
                attempts,
                successes,
                failures,
                timeouts,
                inflight,
                last_latency_us,
                max_latency_us,
            )
    return out


def fnv1a64(text: str) -> int:
    h = 0xCBF29CE484222325
    for byte in text.encode("utf-8"):
        h ^= byte
        h = (h * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h


def control_frame_packet(
    sender_id: int,
    topic_id: int,
    schema_id: int,
    seq: int = 1,
    lane_tag: int = 2,
    payload: bytes = b"",
) -> bytes:
    body = bytearray(52)
    body[0:4] = b"FLSH"
    body[4] = 1
    body[5] = 1
    body[6] = lane_tag
    struct.pack_into("<Q", body, 8, sender_id)
    struct.pack_into("<I", body, 16, topic_id)
    struct.pack_into("<Q", body, 20, schema_id)
    struct.pack_into("<Q", body, 28, seq)
    struct.pack_into("<Q", body, 36, time.monotonic_ns())
    struct.pack_into("<I", body, 44, len(payload))
    crc = zlib.crc32(bytes(body[5:48]) + payload) & 0xFFFFFFFF
    struct.pack_into("<I", body, 48, crc)
    return bytes(body) + payload


class FakeDiscovery:
    def __init__(self, packets, interval=0.03, later_packets=None, switch_after=0.5):
        self.packets = packets
        self.later_packets = later_packets
        self.switch_after = switch_after
        self.interval = interval
        self.stop = threading.Event()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        self.sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
        self.sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        target = ("239.255.77.77", 7401)
        started = time.monotonic()
        while not self.stop.is_set():
            active = self.packets
            if self.later_packets is not None and time.monotonic() - started >= self.switch_after:
                active = self.later_packets
            for packet in active:
                try:
                    self.sock.sendto(packet, target)
                except OSError:
                    pass
            self.stop.wait(self.interval)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.stop.set()
        self.thread.join(timeout=2)
        self.sock.close()


def service_frame_packet(
    sender_id: int,
    topic_id: int,
    schema_id: int,
    seq: int,
    payload: bytes,
) -> bytes:
    header = bytearray(52)
    header[0:4] = b"FLSH"
    header[4] = 1
    header[5] = 3
    header[6] = 4
    struct.pack_into("<Q", header, 8, sender_id)
    struct.pack_into("<I", header, 16, topic_id)
    struct.pack_into("<Q", header, 20, schema_id)
    struct.pack_into("<Q", header, 28, seq)
    struct.pack_into("<Q", header, 36, time.time_ns())
    struct.pack_into("<I", header, 44, len(payload))
    crc = zlib.crc32(bytes(header[5:48]) + payload) & 0xFFFFFFFF
    struct.pack_into("<I", header, 48, crc)
    return bytes(header) + payload


def send_fragmented_service_frame(
    sock, robot_id, topic_id, schema_id, seq, body, message_id, addr
):
    if len(body) <= 60000:
        sock.sendto(
            service_frame_packet(robot_id, topic_id, schema_id, seq, body), addr
        )
        return
    chunk = 60000 - 17
    offset = 0
    while offset < len(body):
        part = body[offset : offset + chunk]
        payload = b"\x7f" + struct.pack("<QII", message_id, offset, len(body)) + part
        sock.sendto(
            service_frame_packet(robot_id, topic_id, schema_id, seq, payload), addr
        )
        offset += len(part)


def decode_service_frame_packet(data: bytes):
    if len(data) < 52 or data[:4] != b"FLSH" or data[4] != 1 or data[5] != 3 or data[6] != 4:
        return None
    payload_len = struct.unpack_from("<I", data, 44)[0]
    payload = data[52:]
    if len(payload) != payload_len:
        return None
    crc = zlib.crc32(data[5:48] + payload) & 0xFFFFFFFF
    if crc != struct.unpack_from("<I", data, 48)[0]:
        return None
    sender_id = struct.unpack_from("<Q", data, 8)[0]
    topic_id = struct.unpack_from("<I", data, 16)[0]
    schema_id = struct.unpack_from("<Q", data, 20)[0]
    seq = struct.unpack_from("<Q", data, 28)[0]
    return sender_id, topic_id, schema_id, seq, payload


def read_varint(data: bytes, pos: int):
    shift = 0
    value = 0
    while pos < len(data):
        b = data[pos]
        pos += 1
        value |= (b & 0x7F) << shift
        if not (b & 0x80):
            return value, pos
        shift += 7
        if shift >= 64:
            return None
    return None


def zigzag_decode(z: int) -> int:
    return z // 2 if z % 2 == 0 else -((z // 2) + 1)


def zigzag_encode(v: int) -> int:
    return (v << 1) if v >= 0 else (((-v) << 1) - 1)


def push_varint(value: int) -> bytes:
    out = bytearray()
    while True:
        b = value & 0x7F
        value >>= 7
        if value:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


class FakeParamEvents:
    """Sends parameter-change event frames to watchers that beacon on discovery."""

    def __init__(self, robot_id, events, delay=0.25):
        self.robot_id = robot_id
        self.events = list(events)
        self.delay = delay
        self.stop = threading.Event()
        self.sources = set()
        self.first_seen = None
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        self.sock.bind(("", 7401))
        mreq = struct.pack(
            "4s4s",
            socket.inet_aton("239.255.77.77"),
            socket.inet_aton("0.0.0.0"),
        )
        self.sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
        self.sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
        self.sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
        self.sock.setblocking(False)
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _event_payload(self, name, value, version):
        nb = name.encode("utf-8")
        vb = value.encode("utf-8")
        return (
            push_varint(len(nb))
            + nb
            + push_varint(len(vb))
            + vb
            + push_varint(version)
        )

    def _run(self):
        topic_id = fnv1a64("flesh/parameter_event") & 0xFFFFFFFF
        schema_id = fnv1a64("flesh.ParameterEvent{name:str;value:str;version:u64;}")
        next_send = 0.0
        while not self.stop.is_set():
            while True:
                try:
                    data, addr = self.sock.recvfrom(8192)
                except OSError:
                    break
                if len(data) >= 18 and data[:4] == b"FLBE" and data[4] == 1 and data[5] == 1:
                    self.sources.add(addr)
                    if self.first_seen is None:
                        self.first_seen = time.monotonic()
            now = time.monotonic()
            if (
                self.sources
                and self.first_seen is not None
                and now - self.first_seen >= self.delay
                and now >= next_send
            ):
                payload = self._event_payload(*self.events[0])
                frame = control_frame_packet(
                    self.robot_id, topic_id, schema_id, 1, lane_tag=2, payload=payload
                )
                for addr in list(self.sources):
                    try:
                        self.sock.sendto(frame, addr)
                    except OSError:
                        pass
                next_send = now + 0.05
            time.sleep(0.01)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.stop.set()
        self.thread.join(timeout=2)
        self.sock.close()


class FakeServiceResponder:
    def __init__(self, robot_id: int, handler):
        self.robot_id = robot_id
        self.handler = handler
        self.calls = []
        self.acks = []
        self.stop = threading.Event()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        self.sock.bind(("0.0.0.0", 0))
        self.port = self.sock.getsockname()[1]
        self.sock.settimeout(0.05)
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _send_body(self, topic_id, schema_id, seq, addr, body, message_id):
        if len(body) <= 60000:
            try:
                self.sock.sendto(
                    service_frame_packet(self.robot_id, topic_id, schema_id, seq, body),
                    addr,
                )
            except OSError:
                pass
            return
        chunk = 60000 - 17
        offset = 0
        while offset < len(body):
            part = body[offset : offset + chunk]
            payload = b"\x7f" + struct.pack("<QII", message_id, offset, len(body)) + part
            try:
                self.sock.sendto(
                    service_frame_packet(self.robot_id, topic_id, schema_id, seq, payload),
                    addr,
                )
            except OSError:
                pass
            offset += len(part)

    def _run(self):
        fragments = {}
        while not self.stop.is_set():
            try:
                data, addr = self.sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            parsed = decode_service_frame_packet(data)
            if parsed is None:
                continue
            sender, topic_id, schema_id, seq, payload = parsed
            if not payload:
                continue
            if payload[0] == 0x7E:
                self.acks.append(payload)
                continue
            if payload[0] == 0x7F:
                if len(payload) < 17:
                    continue
                message_id, offset, total = struct.unpack_from("<QII", payload, 1)
                key = (sender, topic_id, schema_id, seq, message_id)
                state = fragments.get(key)
                if state is None or state[0] != total:
                    state = (total, bytearray(total))
                    fragments[key] = state
                state[1][offset : offset + len(payload) - 17] = payload[17:]
                # Count chunks by checking a sparse chunk bitmap.
                if not hasattr(self, "_fragments_bits"):
                    self._fragments_bits = {}
                bits = self._fragments_bits.setdefault(key, set())
                bits.add(offset // (60000 - 17))
                total_chunks = (total + (60000 - 17) - 1) // (60000 - 17)
                if len(bits) != total_chunks:
                    continue
                payload = bytes(state[1])
                self._fragments_bits.pop(key, None)
            if not payload or payload[0] != 1:
                continue
            req = payload[1:]
            self.calls.append((topic_id, schema_id, seq, req))
            response = self.handler(req)
            if response is None:
                continue
            body = b"\x02" + response
            self._send_body(topic_id, schema_id, seq, addr, body, seq)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.stop.set()
        try:
            self.sock.close()
        except OSError:
            pass
        self.thread.join(timeout=2)


class FakeActionServer:
    def __init__(
        self,
        robot_id: int,
        action_schema: int,
        feedback_schema: int,
        feedbacks=(),
        final_value: int = 0,
        wait_cancel: bool = False,
    ):
        self.robot_id = robot_id
        self.action_schema = action_schema
        self.feedback_schema = feedback_schema
        self.feedbacks = list(feedbacks)
        self.final_value = final_value
        self.wait_cancel = wait_cancel
        self.saw_cancel = False
        self.saw_goal = False
        self.saw_admin_cancel = []
        self.stop = threading.Event()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        self.sock.bind(("0.0.0.0", 0))
        self.port = self.sock.getsockname()[1]
        self.sock.settimeout(0.05)
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _send(self, addr, topic_id, schema_id, seq, payload):
        try:
            self.sock.sendto(
                service_frame_packet(self.robot_id, topic_id, schema_id, seq, payload), addr
            )
        except OSError:
            pass

    def _run(self):
        while not self.stop.is_set():
            try:
                data, addr = self.sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            parsed = decode_service_frame_packet(data)
            if parsed is None:
                continue
            _sender, topic_id, schema_id, seq, payload = parsed
            if not payload:
                continue
            tag = payload[0]
            if tag == 1:
                self.saw_goal = True
                if self.wait_cancel:
                    continue
                for fb in self.feedbacks:
                    self._send(
                        addr,
                        topic_id,
                        self.feedback_schema,
                        seq,
                        b"\x03" + push_varint(fb),
                    )
                self._send(
                    addr,
                    topic_id,
                    self.action_schema,
                    seq,
                    b"\x04\x01" + push_varint(self.final_value),
                )
            elif tag == 5:
                self.saw_cancel = True
                self._send(
                    addr,
                    topic_id,
                    self.action_schema,
                    seq,
                    b"\x04\x02" + push_varint(0),
                )
            elif tag == 6:
                self.saw_admin_cancel.append(seq)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.stop.set()
        try:
            self.sock.close()
        except OSError:
            pass
        self.thread.join(timeout=2)


class FakeTopicNode:
    def __init__(self, robot_id: int, name: str, topic_name: str, schema_id: int = 0x1234):
        self.robot_id = robot_id
        self.topic_name = topic_name
        self.topic_id = fnv1a64(topic_name) & 0xFFFFFFFF
        self.schema_id = schema_id
        self.seq = 1
        self.stop = threading.Event()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        self.sock.bind(("", 7401))
        mreq = struct.pack(
            "4s4s",
            socket.inet_aton("239.255.77.77"),
            socket.inet_aton("0.0.0.0"),
        )
        self.sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
        self.sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
        self.sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
        self.sock.setblocking(False)
        self.packets = [
            beacon_packet(robot_id, 17901, 17902),
            metadata_packet(
                robot_id,
                name,
                topics=[(topic_name, self.topic_id, 2, schema_id, True, False)],
            ),
        ]
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        target = ("239.255.77.77", 7401)
        while not self.stop.is_set():
            for packet in self.packets:
                try:
                    self.sock.sendto(packet, target)
                except OSError:
                    pass
            while True:
                try:
                    data, addr = self.sock.recvfrom(8192)
                except OSError:
                    break
                if (
                    len(data) >= 18
                    and data[:4] == b"FLBE"
                    and data[4] == 1
                    and data[5] == 1
                ):
                    rid = struct.unpack_from("<Q", data, 6)[0]
                    if rid == self.robot_id:
                        continue
                    control_port = struct.unpack_from("<H", data, 14)[0]
                    if control_port == 0:
                        continue
                    frame = control_frame_packet(
                        self.robot_id,
                        self.topic_id,
                        self.schema_id,
                        seq=self.seq,
                    )
                    self.seq += 1
                    try:
                        self.sock.sendto(frame, (addr[0], control_port))
                    except OSError:
                        pass
            self.stop.wait(0.03)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.stop.set()
        self.thread.join(timeout=2)
        self.sock.close()


TENSOR_SCHEMA = fnv1a64("flesh.Tensor.v1")


def tensor_frame(topic, sender_id, seq, dtype_tag, shape, data):
    tid = fnv1a64(topic) & 0xFFFFFFFF
    meta = bytes([dtype_tag, len(shape)]) + b"".join(struct.pack("<Q", d) for d in shape)
    payload = struct.pack("<I", len(meta)) + meta + data
    header = bytearray(52)
    header[0:4] = b"FLSH"
    header[4] = 1
    header[5] = 2
    header[6] = 3
    struct.pack_into("<Q", header, 8, sender_id)
    struct.pack_into("<I", header, 16, tid)
    struct.pack_into("<Q", header, 20, TENSOR_SCHEMA)
    struct.pack_into("<Q", header, 28, seq)
    struct.pack_into("<Q", header, 36, time.time_ns())
    struct.pack_into("<I", header, 44, len(payload))
    crc = zlib.crc32(bytes(header[5:48]) + payload) & 0xFFFFFFFF
    struct.pack_into("<I", header, 48, crc)
    return bytes(header) + payload


class FakeTensorPublisher:
    """Watches echo beacons and sends one tensor frame to the advertised TCP port."""

    def __init__(self, topic_name, shape, values, dtype_tag=1):
        self.topic_name = topic_name
        self.shape = shape
        self.values = values
        self.dtype_tag = dtype_tag
        self.stop = threading.Event()
        self.sent = False
        self.error = None
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        self.sock.bind(("", 7401))
        mreq = struct.pack(
            "4s4s",
            socket.inet_aton("239.255.77.77"),
            socket.inet_aton("0.0.0.0"),
        )
        self.sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
        self.sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
        self.sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
        self.sock.setblocking(False)
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        while not self.stop.is_set() and not self.sent:
            try:
                data, addr = self.sock.recvfrom(8192)
            except OSError:
                time.sleep(0.005)
                continue
            if len(data) >= 18 and data[:4] == b"FLBE" and data[4] == 1 and data[5] == 1:
                bulk = struct.unpack_from("<H", data, 16)[0]
                if not bulk:
                    continue
                data_bytes = struct.pack("<" + "f" * len(self.values), *self.values)
                frame = tensor_frame(
                    self.topic_name, 321, 7, self.dtype_tag, self.shape, data_bytes
                )
                try:
                    conn = socket.create_connection(("127.0.0.1", bulk), timeout=1.0)
                    conn.sendall(frame)
                    conn.close()
                    self.sent = True
                except OSError as exc:
                    self.error = str(exc)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.stop.set()
        self.thread.join(timeout=2)
        self.sock.close()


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

    def test_help_lists_long_options_for_commands(self):
        top = run_cli(["--help"])
        self.assertEqual(top.returncode, 0, top.stderr)
        for opt in (
            "--help",
            "--version",
            "--param",
            "--arg",
            "--timeout-ms",
            "--count",
            "--rate",
            "--lane",
            "--peer",
            "--quiet",
            "--offline",
            "--target",
            "--cancel-after-ms",
        ):
            self.assertIn(opt, top.stderr, opt)
        self.assertNotIn("--once", top.stderr)
        self.assertNotIn("__complete", top.stderr)

        checks = [
            (["run", "--help"], ["--param", "--dev", "--target", "--help"]),
            (["launch", "--help"], ["--arg", "--target", "--help"]),
            (["topic", "--help"], ["info", "--quiet", "--help", "--timeout-ms"]),
            (["topic", "echo", "--help"], ["--count", "--timeout-ms", "--help"]),
            (["node", "--help"], ["--timeout-ms", "--help"]),
            (["param", "--help"], ["--count", "--timeout-ms", "--help"]),
            (["service", "--help"], ["--timeout-ms", "--help"]),
            (["action", "--help"], ["--cancel-after-ms", "--help"]),
            (["workspace", "--help"], ["--help"]),
            (["workspace", "add", "--help"], ["--help"]),
            (["message", "list", "--help"], ["--help"]),
            (["message", "show", "--help"], ["--help"]),
            (["topic", "list", "--help"], ["--help"]),
        ]
        for args, expected in checks:
            out = run_cli(args)
            self.assertEqual(out.returncode, 0, (args, out.stderr))
            for opt in expected:
                self.assertIn(opt, out.stderr, (args, opt))

        removed = run_cli(["topic", "echo", "chatter", "--once"])
        self.assertEqual(removed.returncode, 2)
        self.assertIn("unknown option", removed.stderr)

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
        self.assertIn("FLESH_COMPLETE_SHELL=1", scripts["bash"])
        self.assertIn("FLESH_COMPLETE_SHELL=1", scripts["zsh"])
        self.assertIn("FLESH_COMPLETE_SHELL=1", scripts["fish"])
        self.assertIn("compadd -S ''", scripts["zsh"])
        self.assertNotIn("_describe", scripts["zsh"])
        bad = run_cli(["completion", "tcsh"])
        self.assertEqual(bad.returncode, 2)
        self.assertIn("unknown shell", bad.stderr)

    def test_shell_completion_scripts_execute_in_shells(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            os.symlink(FLESH, bin_dir / "flesh")
            shell_env = os.environ.copy()
            shell_env["PATH"] = str(bin_dir) + os.pathsep + shell_env.get("PATH", "")
            shell_env["XDG_RUNTIME_DIR"] = str(root / "runtime")

            bash = shutil.which("bash")
            self.assertIsNotNone(bash)
            bash_script = root / "flesh.bash"
            bash_script.write_text(run_cli(["completion", "bash"]).stdout)
            bash_cmd = (
                f"source {shlex.quote(str(bash_script))}; "
                "COMP_WORDS=(flesh param ''); COMP_CWORD=2; _flesh_complete; "
                "printf '%s\n' \"${COMPREPLY[@]}\""
            )
            out = subprocess.run(
                [bash, "-c", bash_cmd],
                env=shell_env,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=10,
            )
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("get", out.stdout.splitlines())
            self.assertIn("watch", out.stdout.splitlines())

            zsh = shutil.which("zsh")
            if zsh:
                zsh_script = root / "flesh.zsh"
                zsh_script.write_text(run_cli(["completion", "zsh"]).stdout)
                zsh_cmd = (
                    "compdef() { :; }; "
                    "compadd() { while (( $# )); do "
                    "if [[ \"$1\" == \"--\" ]]; then shift; break; fi; shift; done; "
                    "print -rl -- \"$@\"; }; "
                    f"source {shlex.quote(str(zsh_script))}; "
                    "words=(flesh param ''); _flesh_complete"
                )
                out = subprocess.run(
                    [zsh, "-fc", zsh_cmd],
                    env=shell_env,
                    text=True,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    timeout=10,
                )
                self.assertEqual(out.returncode, 0, out.stderr)
                self.assertIn("get", out.stdout.splitlines())
                self.assertIn("set", out.stdout.splitlines())

            fish = shutil.which("fish")
            if fish:
                fish_script = root / "flesh.fish"
                fish_script.write_text(run_cli(["completion", "fish"]).stdout)
                fish_cmd = (
                    f"source {shlex.quote(str(fish_script))}; "
                    "complete -C 'flesh param '"
                )
                out = subprocess.run(
                    [fish, "-c", fish_cmd],
                    env=shell_env,
                    text=True,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    timeout=10,
                )
                self.assertEqual(out.returncode, 0, out.stderr)
                self.assertIn("get", out.stdout)
                self.assertIn("watch", out.stdout)

    def test_top_level_completion_candidates(self):
        out = run_cli(["__complete", ""], cwd=self.ws)
        self.assertEqual(out.returncode, 0, out.stderr)
        names = out.stdout.splitlines()
        for expected in ("build", "check", "test", "run", "topic", "node", "param", "version"):
            self.assertIn(expected, names)
        self.assertNotIn("completion", names)

    def test_param_commands_read_live_metadata(self):
        robot_id = 4242
        packets = [
            beacon_packet(robot_id),
            metadata_packet(
                robot_id,
                "param_node",
                [("rate_hz", 2, "10"), ("label", 5, "arm"), ("enabled", 1, "false")],
            ),
        ]
        with FakeDiscovery(packets):
            got = run_cli(
                ["param", "get", "param_node", "rate_hz", "--timeout-ms", "400"],
                cwd=self.ws,
            )
            self.assertEqual(got.returncode, 0, got.stderr)
            self.assertEqual(got.stdout, "10\n")

            got_id = run_cli(
                ["param", "get", str(robot_id), "label", "--timeout-ms", "400"],
                cwd=self.ws,
            )
            self.assertEqual(got_id.returncode, 0, got_id.stderr)
            self.assertEqual(got_id.stdout, "arm\n")

            listed = run_cli(
                ["param", "list", "param_node", "--timeout-ms", "400"],
                cwd=self.ws,
            )
            self.assertEqual(listed.returncode, 0, listed.stderr)
            for expected in ("rate_hz", "u64", "label", "str", "enabled", "bool"):
                self.assertIn(expected, listed.stdout)

            dumped = run_cli(
                ["param", "dump", "param_node", "--timeout-ms", "400"],
                cwd=self.ws,
            )
            self.assertEqual(dumped.returncode, 0, dumped.stderr)
            for expected in ("rate_hz", "10", "label", "arm", "enabled", "false"):
                self.assertIn(expected, dumped.stdout)

            missing_param = run_cli(
                ["param", "get", "param_node", "missing", "--timeout-ms", "400"],
                cwd=self.ws,
            )
            self.assertEqual(missing_param.returncode, 1)
            self.assertIn("parameter", missing_param.stderr)

        missing_node = run_cli(
            ["param", "get", "no_such_node", "x", "--timeout-ms", "60"],
            cwd=self.ws,
        )
        self.assertEqual(missing_node.returncode, 1)
        self.assertIn("node", missing_node.stderr)

    def test_malformed_metadata_and_json_are_rejected_safely(self):
        valid = metadata_packet(4242, "fuzz_node", [("rate_hz", 2, "10")])
        malformed = [
            b"FLMD",
            valid[:8],
            valid[:-1],
            valid + b"junk",
            b"FLMD" + bytes([0, 0]) + valid[6:],
            b"FLMD" + bytes([8, 0]) + valid[6:],
            b"FLMD" + bytes([255, 0]) + valid[6:],
            b"FLMD" + bytes([7, 0]) + valid[6:],
            b"not-a-metadata-packet",
            b"\x00" * 64,
            b"FLMD" + bytes(range(32)),
        ]
        with FakeDiscovery(malformed + [beacon_packet(4242), valid]):
            nodes = run_cli(["node", "list", "--timeout-ms", "300"], cwd=self.ws)
        self.assertEqual(nodes.returncode, 0, nodes.stderr)
        self.assertIn("fuzz_node", nodes.stdout)

        bad_tensors = [
            "",
            "{",
            "[]",
            '{"shape":[2],"data":[1]}',
            '{"dtype":"nope","shape":[1]}',
            '{"shape":[-1]}',
            '{"shape":[1,2,3,4,5]}',
            '{"dtype":"i8","shape":[1],"data":[999]}',
            '{"dtype":"f32","shape":[2],"data":"bad"}',
        ]
        for payload in bad_tensors:
            out = run_cli(
                [
                    "topic",
                    "pub",
                    "camera",
                    "Tensor",
                    payload,
                    "--count",
                    "1",
                    "--peer",
                    "127.0.0.1:1",
                ],
                cwd=self.ws,
            )
            self.assertEqual(out.returncode, 1, (payload, out.stdout, out.stderr))
            self.assertNotIn("Traceback", out.stderr)

    def test_param_commands_accept_v1_metadata_without_params(self):
        packets = [
            beacon_packet(4343, 17110, 17111),
            metadata_packet(4343, "legacy_node", version=1),
        ]
        with FakeDiscovery(packets):
            out = run_cli(
                ["param", "list", "legacy_node", "--timeout-ms", "400"],
                cwd=self.ws,
            )
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("0 parameter(s)", out.stdout)
            missing = run_cli(
                ["param", "get", "legacy_node", "x", "--timeout-ms", "400"],
                cwd=self.ws,
            )
            self.assertEqual(missing.returncode, 1)

    def test_param_commands_report_ambiguous_names(self):
        packets = [
            beacon_packet(101, 17101, 17102),
            beacon_packet(102, 17103, 17104),
            metadata_packet(101, "dup_node", [("x", 2, "1")]),
            metadata_packet(102, "dup_node", [("x", 2, "2")]),
        ]
        with FakeDiscovery(packets):
            out = run_cli(
                ["param", "get", "dup_node", "x", "--timeout-ms", "400"],
                cwd=self.ws,
            )
            self.assertEqual(out.returncode, 1)
            self.assertIn("ambiguous", out.stderr)
            self.assertIn("101", out.stderr)
            self.assertIn("102", out.stderr)

    def test_param_completion_uses_cache_and_params(self):
        runtime = self.ws / "runtime"
        runtime.mkdir()
        cache = runtime / "flesh-active-cache"
        cache.write_text(
            f"time {time.monotonic_ns()}\n"
            "node 10 talker\n"
            "node 20 listener\n"
            "param 10 rate_hz\n"
            "param 10 label\n"
            "param 20 mode\n"
        )

        def complete(*args):
            out = run_cli(
                ["__complete", *args],
                cwd=self.ws,
                env={"XDG_RUNTIME_DIR": str(runtime)},
            )
            self.assertEqual(out.returncode, 0, out.stderr)
            return out.stdout.splitlines()

        self.assertIn("param", complete(""))
        for sub in ("get", "set", "watch", "list", "dump", "help"):
            self.assertIn(sub, complete("param", ""))
        nodes = complete("param", "get", "")
        self.assertIn("talker", nodes)
        self.assertIn("listener", nodes)
        talker_params = complete("param", "get", "talker", "")
        self.assertIn("rate_hz", talker_params)
        self.assertIn("label", talker_params)
        self.assertNotIn("mode", talker_params)
        id_params = complete("param", "get", "10", "")
        self.assertIn("rate_hz", id_params)
        self.assertIn("label", id_params)
        self.assertNotIn("mode", id_params)
        watch_nodes = complete("param", "watch", "")
        self.assertIn("talker", watch_nodes)
        watch_params = complete("param", "watch", "talker", "")
        self.assertIn("rate_hz", watch_params)
        self.assertNotIn("mode", watch_params)
        watch_flags = complete("param", "watch", "--")
        self.assertIn("--count", watch_flags)
        self.assertIn("--timeout-ms", watch_flags)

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

    def test_workspace_wrapped_commands_keep_shell_state(self):
        self.runtime = self.ws / "runtime"
        q = shlex.quote
        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(self.ws))} >/dev/null
            timeout 10 {q(FLESH)} workspace list
            timeout 10 env TEST_WRAP=1 {q(FLESH)} __complete run ""
        """
        out = self.run_shell(script, cwd="/tmp")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn(str(self.ws.resolve()), out.stdout)
        self.assertIn("demo", out.stdout.splitlines())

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

    def test_workspace_lookup_for_list_message_topic_and_completion(self):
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
            + '    let svc = node.advertise_service("svc_not_a_topic")\n'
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
            echo '==message-list=='
            {q(FLESH)} message list
            echo '==message-show=='
            {q(FLESH)} message show demo.Ping
            echo '==topic-cmd=='
            {q(FLESH)} topic info cmd --timeout-ms 1
            echo '==topic-chat=='
            {q(FLESH)} topic info chat --timeout-ms 1
            echo '==comp-messages=='
            {q(FLESH)} __complete message show ""
            echo '==comp-pub-messages=='
            {q(FLESH)} __complete topic pub cmd ""
            echo '==svc-info=='
            {q(FLESH)} topic info svc_not_a_topic --timeout-ms 1 2>&1 || true
        """
        out = self.run_shell(script, cwd="/tmp")
        self.assertEqual(out.returncode, 0, out.stderr)

        def section(name):
            body = out.stdout.split(f"=={name}==\n", 1)[1]
            return body.split("==", 1)[0]

        listed = section("list")
        self.assertIn("demo", listed)
        self.assertIn("other", listed)
        message_list = section("message-list")
        self.assertIn("demo.Ping", message_list)
        self.assertIn("other.Ping", message_list)
        self.assertIn("Message demo.Ping", section("message-show"))
        cmd_info = section("topic-cmd")
        self.assertIn("Topic cmd", cmd_info)
        self.assertIn("demo.Ping", cmd_info)
        chat_info = section("topic-chat")
        self.assertIn("Topic chat", chat_info)
        self.assertIn("other.Ping", chat_info)
        comp_messages = section("comp-messages")
        self.assertIn("demo.Ping", comp_messages)
        self.assertIn("other.Ping", comp_messages)
        comp_pub = section("comp-pub-messages")
        self.assertIn("demo.Ping", comp_pub)
        svc_info = section("svc-info")
        self.assertIn("topic not found", svc_info)
        self.assertNotIn("Topic svc_not_a_topic", svc_info)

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

    def test_completion_respects_option_placement(self):
        def complete(args, cwd=None):
            out = run_cli(["__complete", *args], cwd=cwd or self.ws)
            self.assertEqual(out.returncode, 0, out.stderr)
            return out.stdout.splitlines()

        before = complete(["run", "--"])
        for opt in ("--dev", "--release", "--symbols", "--target", "--offline", "--param", "--help"):
            self.assertIn(opt, before)
        after_pkg = complete(["run", "demo", "--"])
        self.assertIn("--dev", after_pkg)
        self.assertIn("--param", after_pkg)
        self.assertIn("--help", after_pkg)
        after_node = complete(["run", "demo", "talker", "--"])
        self.assertEqual(after_node, ["--param"])
        after_separator = complete(["run", "demo", "talker", "--", "--"])
        self.assertEqual(after_separator, [])
        after_separator_value = complete(["run", "demo", "talker", "--", "--lane", ""])
        self.assertEqual(after_separator_value, [])
        after_help = complete(["topic", "--help", ""])
        self.assertEqual(after_help, [])

        # --param values do not shift package/node completion.
        pkg = complete(["run", "--param", "n=10", ""])
        self.assertIn("demo", pkg)
        node = complete(["run", "--param", "n=10", "demo", ""])
        self.assertIn("talker", node)

        # launch list accepts --help only before its optional package.
        self.assertEqual(complete(["launch", "list", "demo", "--"]), [])
        self.assertIn("--help", complete(["launch", "list", "--"]))

        # build/check/test DIR is only positional when it is the first arg.
        self.assertEqual(complete(["build", "--dev", ""]), [])
        self.assertIn("--release", complete(["build", "demo", "--"]))
        self.assertEqual(complete(["list", "demo", "--"]), [])
        self.assertIn("--help", complete(["list", "--"]))

        # Subcommand-level --help completion.
        for cmd in ("message", "topic", "node", "param", "service", "action", "workspace"):
            self.assertIn("--help", complete([cmd, "--"]), cmd)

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
            ["message", "list", ""],
            ["message", "show", "demo.Ping", ""],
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

    def test_list_and_message_commands(self):
        listed = run_cli(["list", str(self.ws)])
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertIn("demo", listed.stdout)
        self.assertIn("1 package(s)", listed.stdout)

        messages = run_cli(["message", "list", str(self.ws)])
        self.assertEqual(messages.returncode, 0, messages.stderr)
        self.assertIn("demo.Ping", messages.stdout)
        self.assertRegex(messages.stdout, r"0x[0-9a-f]{16}")
        self.assertIn("Ping.msg", messages.stdout)

        shown = run_cli(["message", "show", "demo.Ping", str(self.ws)])
        self.assertEqual(shown.returncode, 0, shown.stderr)
        self.assertIn("Message demo.Ping", shown.stdout)
        self.assertIn("0x", shown.stdout)

        missing = run_cli(["message", "show", "Missing", str(self.ws)])
        self.assertEqual(missing.returncode, 1)
        self.assertIn("message not found", missing.stderr)

    def test_launch_list_reads_yaml_descriptions_and_packages(self):
        demo = self.ws / "demo"
        (demo / "launch").mkdir()
        (demo / "launch" / "one.yaml").write_text(
            "# top comment\n"
            'description: "Demo # launch"  # trailing comment\n'
            "arguments:\n"
            "  count: 5\n"
            "nodes:\n"
            "  - name: talker\n"
            "    package: demo\n"
            "    executable: talker\n"
            '    args: ["--count", "${count}"]\n'
            "    env:\n"
            '      FLESH_ROBOT_ID: "1"\n'
            "    params:\n"
            "      rate_hz: 10\n"
        )
        (demo / "launch" / "two.yaml").write_text(
            "description: 'Single quoted'\n"
            "nodes:\n"
            "  - package: demo\n"
            "    executable: talker\n"
        )
        listed = run_cli(["launch", "list", "demo"], cwd=self.ws)
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertIn("one.yaml", listed.stdout)
        self.assertIn("two.yaml", listed.stdout)
        self.assertIn("Demo # launch", listed.stdout)
        self.assertIn("Single quoted", listed.stdout)
        self.assertIn("2 launch file(s)", listed.stdout)

        all_pkgs = run_cli(["launch", "list"], cwd=self.ws)
        self.assertEqual(all_pkgs.returncode, 0, all_pkgs.stderr)
        self.assertIn("demo", all_pkgs.stdout)
        self.assertIn("one.yaml", all_pkgs.stdout)

        missing = run_cli(["launch", "list", "missing_pkg"], cwd=self.ws)
        self.assertEqual(missing.returncode, 1)
        self.assertIn("package not found", missing.stderr)

        no_files = run_cli(["launch", "list", "demo", "extra"], cwd=self.ws)
        self.assertEqual(no_files.returncode, 2)

    def test_launch_list_respects_workspace_priority(self):
        self.runtime = self.ws / "runtime"
        target = self.ws / "target"
        target.mkdir()
        (target / "workspace.blood").write_text('Workspace { members: ["shared"] }\n')
        shared = make_package(target, "shared", node="talker")
        (shared / "launch").mkdir()
        (shared / "launch" / "target.yaml").write_text(
            "description: Target launch\nnodes:\n  - package: shared\n    executable: talker\n"
        )
        under = self.ws / "under"
        under.mkdir()
        (under / "workspace.blood").write_text('Workspace { members: ["shared", "extra"] }\n')
        ushared = make_package(under, "shared", node="talker")
        (ushared / "launch").mkdir()
        (ushared / "launch" / "under.yaml").write_text(
            "description: Under launch\nnodes:\n  - package: shared\n    executable: talker\n"
        )
        uextra = make_package(under, "extra", node="worker")
        (uextra / "launch").mkdir()
        (uextra / "launch" / "extra.yaml").write_text(
            "description: Extra launch\nnodes:\n  - package: extra\n    executable: worker\n"
        )
        q = shlex.quote
        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(under))} >/dev/null
            cd {q(str(target))}
            echo ==shared==
            {q(FLESH)} launch list shared
            echo ==all==
            {q(FLESH)} launch list
        """
        out = self.run_shell(script, cwd=target)
        self.assertEqual(out.returncode, 0, out.stderr)
        shared_out = out.stdout.split("==shared==", 1)[1].split("==", 1)[0]
        all_out = out.stdout.split("==all==", 1)[1]
        self.assertIn("target.yaml", shared_out)
        self.assertNotIn("under.yaml", shared_out)
        self.assertIn("target.yaml", all_out)
        self.assertNotIn("under.yaml", all_out)
        self.assertIn("extra.yaml", all_out)

    def test_launch_list_reports_yaml_errors_with_location(self):
        demo = self.ws / "demo"
        (demo / "launch").mkdir()
        bad_path = demo / "launch" / "bad.yaml"
        cases = [
            ("\tnodes:\n  - package: demo\n    executable: talker\n", "tab"),
            ("nodes:\n  - name: x\n   package: demo\n    executable: talker\n", "indent"),
            ('description: "oops\nnodes: []\n', "string"),
            ("description: &anchor hello\nnodes: []\n", "anchor"),
            ("description: |\n  hello\nnodes: []\n", "block"),
            ("---\nnodes: []\n", "document"),
            ("description: a\ndescription: b\nnodes: []\n", "duplicate"),
            ("nodes: [a, b\n", "sequence"),
        ]
        for text, word in cases:
            bad_path.write_text(text)
            out = run_cli(["launch", "list", "demo"], cwd=self.ws)
            self.assertEqual(out.returncode, 1, (text, out.stdout, out.stderr))
            self.assertIn(str(bad_path.resolve()), out.stderr)
            self.assertRegex(out.stderr, r"bad\.yaml:\d+:\d+: ")
            self.assertIn(word.lower(), out.stderr.lower())

    def _launch_fixture(self):
        self.runtime = self.ws / "runtime"
        target = self.ws / "target"
        target.mkdir()
        (target / "workspace.blood").write_text('Workspace { members: ["app"] }\n')
        app = make_package(target, "app", deps=["core"], node="talker")
        (app / "src" / "listener.blood").write_text(
            "namespace app.listener\n\npub fn main() -> i32 {\n    0\n}\n"
        )
        (app / "launch").mkdir()
        under = self.ws / "under"
        under.mkdir()
        (under / "workspace.blood").write_text('Workspace { members: ["core"] }\n')
        make_package(under, "core")
        bin_dir, blood_log = install_launch_blood(self.ws)
        env = {
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "FAKE_BLOOD_LOG": str(blood_log),
            "FAKE_LAUNCH_LOG": str(self.ws / "launch-events.log"),
        }
        return target, app, under, blood_log, env

    def test_launch_runs_nodes_with_args_env_and_cwd(self):
        target, app, under, blood_log, env = self._launch_fixture()
        (app / "launch" / "demo.yaml").write_text(
            "arguments:\n"
            "  count: 2\n"
            "nodes:\n"
            "  - name: talker\n"
            "    package: app\n"
            "    executable: talker\n"
            '    args: ["--count", "${count}"]\n'
            "    env:\n"
            "      NODE_TAG: alpha\n"
            "      FLESH_PARAMS: '{\"from_env\":1,\"rate_hz\":5}'\n"
            "    params:\n"
            "      rate_hz: 10\n"
            "      label: talker-${count}\n"
            "  - name: listener\n"
            "    package: app\n"
            "    executable: listener\n"
            "    env:\n"
            "      NODE_TAG: beta\n"
            "    params:\n"
            "      mode: quiet\n"
        )
        q = shlex.quote
        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(under))} >/dev/null
            cd {q(str(target))}
            {q(FLESH)} launch app demo --arg count=4
        """
        run_env = dict(env)
        run_env["FLESH_PARAMS"] = '{"inherited":1,"rate_hz":99}'
        out = self.run_shell(script, cwd=target, env=run_env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("[talker] out:app.talker.main tag=alpha", out.stdout)
        self.assertIn("[talker] err:app.talker.main tag=alpha", out.stdout)
        self.assertIn("[listener] out:app.listener.main tag=beta", out.stdout)
        self.assertIn("[listener] err:app.listener.main tag=beta", out.stdout)

        events = read_blood_log(self.ws / "launch-events.log")
        starts = {e["entry"]: e for e in events if e["event"] == "start"}
        self.assertEqual(set(starts), {"app.talker.main", "app.listener.main"})
        talker = starts["app.talker.main"]
        listener = starts["app.listener.main"]
        self.assertEqual(Path(talker["cwd"]), (target / "app").resolve())
        self.assertEqual(Path(listener["cwd"]), (target / "app").resolve())
        self.assertEqual(talker["argv"], ["--count", "4"])
        self.assertEqual(listener["argv"], [])
        self.assertEqual(talker["env"]["NODE_TAG"], "alpha")
        self.assertEqual(listener["env"]["NODE_TAG"], "beta")
        talker_params = json.loads(talker["env"]["FLESH_PARAMS"])
        listener_params = json.loads(listener["env"]["FLESH_PARAMS"])
        self.assertEqual(
            talker_params,
            {"inherited": 1, "from_env": 1, "rate_hz": 10, "label": "talker-4"},
        )
        self.assertEqual(
            listener_params,
            {"inherited": 1, "rate_hz": 99, "mode": "quiet"},
        )
        builds = read_blood_log(blood_log)
        self.assertEqual(len(builds), 2, builds)
        for call in builds:
            stage_root = Path(call["workspace_root"])
            self.assertNotEqual(stage_root, target.resolve())
            self.assertFalse(stage_root.exists())

    def test_launch_builds_once_and_forwards_build_flags(self):
        target, app, under, blood_log, env = self._launch_fixture()
        (app / "launch" / "multi.yaml").write_text(
            "nodes:\n"
            "  - name: talker\n"
            "    package: app\n"
            "    executable: talker\n"
            "    env:\n"
            "      NODE_TAG: one\n"
            "  - name: talker2\n"
            "    package: app\n"
            "    executable: talker\n"
            "    env:\n"
            "      NODE_TAG: two\n"
            "  - name: listener\n"
            "    package: app\n"
            "    executable: listener\n"
        )
        q = shlex.quote
        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(under))} >/dev/null
            cd {q(str(target))}
            {q(FLESH)} launch --release --target linux app multi
        """
        out = self.run_shell(script, cwd=target, env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        builds = read_blood_log(blood_log)
        self.assertEqual(len(builds), 2, builds)
        symbols = {call["args"][1] for call in builds}
        self.assertEqual(symbols, {"app.talker.main", "app.listener.main"})
        for call in builds:
            self.assertEqual(call["args"][4:], ["--release", "--target", "linux"])
        self.assertIn("[talker2] out:app.talker.main tag=two", out.stdout)
        events = read_blood_log(self.ws / "launch-events.log")
        start_entries = [e["entry"] for e in events if e["event"] == "start"]
        self.assertEqual(start_entries.count("app.talker.main"), 2)
        self.assertEqual(start_entries.count("app.listener.main"), 1)

    def test_launch_rejects_invalid_inputs_before_spawning(self):
        target, app, under, blood_log, env = self._launch_fixture()
        launch_path = app / "launch" / "bad.yaml"
        valid = (
            "nodes:\n"
            "  - package: app\n"
            "    executable: talker\n"
        )
        cases = [
            (
                "arguments:\n  x: 1\n" + valid,
                ["--arg", "missing=1"],
                "unknown launch argument",
            ),
            (
                "nodes:\n  - package: app\n    executable: talker\n"
                '    args: ["${missing}"]\n',
                [],
                "unknown launch argument",
            ),
            (
                "nodes:\n"
                "  - name: same\n    package: app\n    executable: talker\n"
                "  - name: same\n    package: app\n    executable: listener\n",
                [],
                "duplicate",
            ),
            (
                "nodes:\n  - package: app\n    executable: nope\n",
                [],
                "not found",
            ),
            (
                "nodes:\n"
                "  - package: app\n    executable: talker\n"
                "    env:\n      FLESH_PARAMS: '{bad'\n",
                [],
                "FLESH_PARAMS",
            ),
            (
                "nodes:\n"
                "  - package: app\n    executable: talker\n"
                "    params:\n      x: null\n",
                [],
                "null",
            ),
            (
                "nodes:\n\t- package: app\n    executable: talker\n",
                [],
                "tab",
            ),
            (
                "includes:\n  - package: app\n    file: missing\n",
                [],
                "not found",
            ),
            (
                "includes:\n  - package: app\n    file: bad\n",
                [],
                "cycle",
            ),
            (
                "nodes:\n  - package: app\n    executable: talker\n"
                "    remappings: [\"missing_sep\"]\n",
                [],
                "from:=to",
            ),
            (
                "nodes:\n  - package: app\n    executable: talker\n"
                "    respawn: maybe\n",
                [],
                "boolean",
            ),
        ]
        for text, extra_args, needle in cases:
            launch_path.write_text(text)
            for log_path in (blood_log, self.ws / "launch-events.log"):
                if log_path.exists():
                    log_path.unlink()
            out = run_cli(["launch", "app", "bad", *extra_args], cwd=target, env=env)
            self.assertNotEqual(out.returncode, 0, (text, out.stdout, out.stderr))
            self.assertIn(needle.lower(), out.stderr.lower(), (text, out.stderr))
            self.assertFalse(blood_log.exists(), (text, read_blood_log(blood_log) if blood_log.exists() else None))
            self.assertFalse((self.ws / "launch-events.log").exists())

        launch_path.write_text(valid)
        bad_env = dict(env)
        bad_env["FLESH_PARAMS"] = "{bad"
        out = run_cli(["launch", "app", "bad"], cwd=target, env=bad_env)
        self.assertEqual(out.returncode, 1)
        self.assertIn("FLESH_PARAMS", out.stderr)
        self.assertFalse(blood_log.exists())
        missing = run_cli(["launch", "app", "missing"], cwd=target, env=env)
        self.assertEqual(missing.returncode, 1)
        self.assertIn("launch file not found", missing.stderr)

    def test_launch_failure_stops_siblings(self):
        target, app, under, blood_log, env = self._launch_fixture()
        (app / "launch" / "fail.yaml").write_text(
            "nodes:\n"
            "  - name: talker\n    package: app\n    executable: talker\n"
            "  - name: listener\n    package: app\n    executable: listener\n"
        )
        cfg = self.ws / "launch-config.json"
        cfg.write_text(
            json.dumps(
                {
                    "app.talker.main": {"delay": 0.1, "code": 3},
                    "app.listener.main": {"delay": 5.0, "code": 0},
                }
            )
        )
        run_env = dict(env)
        run_env["FAKE_LAUNCH_CONFIG"] = str(cfg)
        q = shlex.quote
        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(under))} >/dev/null
            cd {q(str(target))}
            {q(FLESH)} launch app fail
        """
        start = time.monotonic()
        out = self.run_shell(script, cwd=target, env=run_env)
        elapsed = time.monotonic() - start
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertLess(elapsed, 3.0)
        events = read_blood_log(self.ws / "launch-events.log")
        self.assertTrue(any(e["event"] == "term" and e["entry"] == "app.listener.main" for e in events))
        builds = read_blood_log(blood_log)
        for call in builds:
            self.assertFalse(Path(call["workspace_root"]).exists())

    def test_launch_successful_child_keeps_siblings_running(self):
        target, app, under, blood_log, env = self._launch_fixture()
        (app / "launch" / "ok.yaml").write_text(
            "nodes:\n"
            "  - name: talker\n    package: app\n    executable: talker\n"
            "  - name: listener\n    package: app\n    executable: listener\n"
        )
        cfg = self.ws / "launch-config.json"
        cfg.write_text(
            json.dumps(
                {
                    "app.talker.main": {"delay": 0.05, "code": 0},
                    "app.listener.main": {"delay": 0.3, "code": 0},
                }
            )
        )
        run_env = dict(env)
        run_env["FAKE_LAUNCH_CONFIG"] = str(cfg)
        q = shlex.quote
        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(under))} >/dev/null
            cd {q(str(target))}
            {q(FLESH)} launch app ok
        """
        start = time.monotonic()
        out = self.run_shell(script, cwd=target, env=run_env)
        elapsed = time.monotonic() - start
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertGreaterEqual(elapsed, 0.25)
        events = read_blood_log(self.ws / "launch-events.log")
        exits = {e["entry"]: e["code"] for e in events if e["event"] == "exit"}
        self.assertEqual(exits, {"app.talker.main": 0, "app.listener.main": 0})

    def test_launch_ctrl_c_stops_children(self):
        target, app, under, blood_log, env = self._launch_fixture()
        (app / "launch" / "sleepy.yaml").write_text(
            "nodes:\n"
            "  - name: talker\n    package: app\n    executable: talker\n"
            "  - name: listener\n    package: app\n    executable: listener\n"
        )
        cfg = self.ws / "launch-config.json"
        cfg.write_text(
            json.dumps(
                {
                    "app.talker.main": {"delay": 5.0, "code": 0},
                    "app.listener.main": {"delay": 5.0, "code": 0},
                }
            )
        )
        run_env = self.shell_env()
        run_env.update(env)
        run_env["FAKE_LAUNCH_CONFIG"] = str(cfg)
        proc = subprocess.Popen(
            [FLESH, "launch", "app", "sleepy"],
            cwd=target,
            env=run_env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            deadline = time.monotonic() + 5.0
            events = []
            while time.monotonic() < deadline:
                if (self.ws / "launch-events.log").exists():
                    events = read_blood_log(self.ws / "launch-events.log")
                    if len([e for e in events if e["event"] == "start"]) >= 2:
                        break
                time.sleep(0.05)
            self.assertGreaterEqual(len([e for e in events if e["event"] == "start"]), 2)
            proc.send_signal(signal.SIGINT)
            stdout, stderr = proc.communicate(timeout=5)
            self.assertEqual(proc.returncode, 130, (stdout, stderr))
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        events = read_blood_log(self.ws / "launch-events.log")
        terms = {e["entry"] for e in events if e["event"] == "term"}
        self.assertEqual(terms, {"app.talker.main", "app.listener.main"})
        builds = read_blood_log(blood_log)
        for call in builds:
            self.assertFalse(Path(call["workspace_root"]).exists())

    def test_launch_v2_namespaces_remappings_and_includes(self):
        target, app, under, blood_log, env = self._launch_fixture()
        (app / "launch" / "base.yaml").write_text(
            "arguments:\n"
            "  count: 1\n"
            "namespace: robot1\n"
            "remappings:\n"
            "  chatter: /shared/chatter\n"
            "nodes:\n"
            "  - name: talker\n"
            "    package: app\n"
            "    executable: talker\n"
            "    args: [\"--count\", \"${count}\"]\n"
            "    namespace: arm\n"
            "    remappings:\n"
            "      chatter: /arm/chatter\n"
            "    env:\n"
            "      NODE_TAG: base\n"
        )
        (app / "launch" / "main.yaml").write_text(
            "arguments:\n"
            "  count: 2\n"
            "namespace: /fleet\n"
            "includes:\n"
            "  - package: app\n"
            "    file: base\n"
            "    args:\n"
            "      count: 3\n"
            "    namespace: left\n"
            "    remappings:\n"
            "      extra: /x\n"
            "nodes:\n"
            "  - name: talker\n"
            "    package: app\n"
            "    executable: talker\n"
            "    namespace: right\n"
            '    remappings: ["chatter:=/right/chatter", "extra:=/y"]\n'
            "    env:\n"
            "      NODE_TAG: main\n"
            "  - name: listener\n"
            "    package: app\n"
            "    executable: listener\n"
        )
        q = shlex.quote
        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(under))} >/dev/null
            cd {q(str(target))}
            {q(FLESH)} launch app main
        """
        out = self.run_shell(script, cwd=target, env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        # Include executes with its own args, inherited namespace/remappings.
        self.assertIn("[fleet/left/robot1/arm/talker] out:app.talker.main tag=base", out.stdout)
        self.assertIn("[fleet/right/talker] out:app.talker.main tag=main", out.stdout)
        self.assertIn("[fleet/listener] out:app.listener.main tag=", out.stdout)

        events = read_blood_log(self.ws / "launch-events.log")
        talker_starts = [e for e in events if e["event"] == "start" and e["entry"] == "app.talker.main"]
        self.assertEqual(len(talker_starts), 2, talker_starts)
        by_tag = {e["env"].get("NODE_TAG"): e for e in talker_starts}
        base = by_tag["base"]
        main = by_tag["main"]
        self.assertEqual(base["argv"], ["--count", "3"])
        self.assertEqual(base["env"]["FLESH_NAMESPACE"], "/fleet/left/robot1/arm")
        self.assertIn("extra:=/x", base["env"]["FLESH_REMAPPINGS"])
        self.assertIn("chatter:=/shared/chatter", base["env"]["FLESH_REMAPPINGS"])
        self.assertIn("chatter:=/arm/chatter", base["env"]["FLESH_REMAPPINGS"])
        self.assertEqual(main["argv"], [])
        self.assertEqual(main["env"]["FLESH_NAMESPACE"], "/fleet/right")
        self.assertEqual(
            main["env"]["FLESH_REMAPPINGS"],
            "chatter:=/right/chatter;extra:=/y",
        )
        listener_starts = [e for e in events if e["event"] == "start" and e["entry"] == "app.listener.main"]
        self.assertEqual(len(listener_starts), 1)
        self.assertEqual(listener_starts[0]["env"]["FLESH_NAMESPACE"], "/fleet")
        self.assertNotIn("FLESH_REMAPPINGS", listener_starts[0]["env"])

        # Each distinct package/entry is still built once.
        builds = read_blood_log(blood_log)
        self.assertEqual(len(builds), 2, builds)

    def test_launch_v2_respawn_restarts_exited_node(self):
        target, app, under, blood_log, env = self._launch_fixture()
        (app / "launch" / "respawn.yaml").write_text(
            "namespace: fleet\n"
            "nodes:\n"
            "  - name: talker\n"
            "    package: app\n"
            "    executable: talker\n"
            "    respawn: true\n"
            "    respawn_delay_ms: 20\n"
            "    env:\n"
            "      NODE_TAG: worker\n"
            "  - name: listener\n"
            "    package: app\n"
            "    executable: listener\n"
            "    env:\n"
            "      NODE_TAG: steady\n"
        )
        cfg = self.ws / "launch-respawn.json"
        cfg.write_text(
            json.dumps(
                {
                    "app.talker.main": {"delay": 30.0, "code": 0},
                    "app.listener.main": {"delay": 30.0, "code": 0},
                }
            )
        )
        run_env = self.shell_env()
        run_env.update(env)
        run_env["FAKE_LAUNCH_CONFIG"] = str(cfg)
        proc = subprocess.Popen(
            [FLESH, "launch", "app", "respawn"],
            cwd=target,
            env=run_env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            deadline = time.monotonic() + 5.0
            starts = []
            while time.monotonic() < deadline:
                if (self.ws / "launch-events.log").exists():
                    events = read_blood_log(self.ws / "launch-events.log")
                    starts = [e for e in events if e["event"] == "start"]
                    entries = {e["entry"] for e in starts}
                    if entries == {"app.talker.main", "app.listener.main"}:
                        break
                time.sleep(0.05)
            self.assertEqual(len(starts), 2, starts)
            first_talker = next(e for e in starts if e["entry"] == "app.talker.main")
            os.kill(first_talker["pid"], signal.SIGKILL)
            deadline = time.monotonic() + 5.0
            restarted = []
            while time.monotonic() < deadline:
                events = read_blood_log(self.ws / "launch-events.log")
                restarted = [
                    e
                    for e in events
                    if e["event"] == "start"
                    and e["entry"] == "app.talker.main"
                    and e["pid"] != first_talker["pid"]
                ]
                if restarted:
                    break
                time.sleep(0.05)
            self.assertTrue(restarted)
            self.assertEqual(restarted[0]["env"]["NODE_TAG"], "worker")
            self.assertEqual(restarted[0]["env"]["FLESH_NAMESPACE"], "/fleet")
            proc.send_signal(signal.SIGINT)
            stdout, stderr = proc.communicate(timeout=5)
            self.assertEqual(proc.returncode, 130, (stdout, stderr))
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        events = read_blood_log(self.ws / "launch-events.log")
        before_count = len(events)
        time.sleep(0.2)
        events_after = read_blood_log(self.ws / "launch-events.log")
        new_events = events_after[before_count:]
        new_talker_starts = [
            e
            for e in new_events
            if e["event"] == "start" and e["entry"] == "app.talker.main"
        ]
        self.assertEqual(new_talker_starts, [])

    def test_launch_v2_enabled_condition_and_required_arguments(self):
        target, app, under, blood_log, env = self._launch_fixture()
        (app / "launch" / "conditional.yaml").write_text(
            "arguments:\n"
            "  enabled_node: false\n"
            "  label: null\n"
            "nodes:\n"
            "  - name: talker\n"
            "    package: app\n"
            "    executable: talker\n"
            "    enabled: ${enabled_node}\n"
            "    env:\n"
            "      NODE_TAG: ${label}\n"
            "  - name: listener\n"
            "    package: app\n"
            "    executable: listener\n"
            "    env:\n"
            "      NODE_TAG: fixed\n"
        )
        q = shlex.quote
        # Missing required --arg is rejected before building.
        missing = self.run_shell(
            f"set -eu; {q(FLESH)} workspace add {q(str(under))} >/dev/null; cd {q(str(target))}; {q(FLESH)} launch app conditional",
            cwd=target,
            env=env,
        )
        self.assertEqual(missing.returncode, 1, (missing.stdout, missing.stderr))
        self.assertIn("missing required launch argument", missing.stderr)

        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(under))} >/dev/null
            cd {q(str(target))}
            {q(FLESH)} launch app conditional --arg label=skip --arg enabled_node=false
        """
        skipped = self.run_shell(script, cwd=target, env=env)
        self.assertEqual(skipped.returncode, 0, (skipped.stdout, skipped.stderr))
        events = read_blood_log(self.ws / "launch-events.log")
        entries = [e["entry"] for e in events if e["event"] == "start"]
        self.assertNotIn("app.talker.main", entries)
        self.assertIn("app.listener.main", entries)

        script_on = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(under))} >/dev/null
            cd {q(str(target))}
            {q(FLESH)} launch app conditional --arg label=run --arg enabled_node=true
        """
        enabled = self.run_shell(script_on, cwd=target, env=env)
        self.assertEqual(enabled.returncode, 0, (enabled.stdout, enabled.stderr))
        events = read_blood_log(self.ws / "launch-events.log")
        talker = [e for e in events if e["event"] == "start" and e["entry"] == "app.talker.main"]
        self.assertTrue(talker)
        self.assertEqual(talker[-1]["env"]["NODE_TAG"], "run")

        (app / "launch" / "dupargs.yaml").write_text(
            "arguments:\n  x: 1\n  x: 2\nnodes:\n  - package: app\n    executable: listener\n"
        )
        dup = self.run_shell(
            f"set -eu; {q(FLESH)} workspace add {q(str(under))} >/dev/null; cd {q(str(target))}; {q(FLESH)} launch app dupargs",
            cwd=target,
            env=env,
        )
        self.assertEqual(dup.returncode, 1)
        self.assertIn("duplicate", dup.stderr)

    def test_launch_v2_respawn_limit_backoff_and_on_exit_policies(self):
        target, app, under, blood_log, env = self._launch_fixture()
        (app / "launch" / "limited.yaml").write_text(
            "nodes:\n"
            "  - name: talker\n"
            "    package: app\n"
            "    executable: talker\n"
            "    respawn: true\n"
            "    respawn_max: 2\n"
            "    respawn_delay_ms: 10\n"
            "    respawn_max_delay_ms: 20\n"
        )
        cfg = self.ws / "launch-limited.json"
        cfg.write_text(json.dumps({"app.talker.main": {"delay": 0.01, "code": 0}}))
        run_env = dict(env)
        run_env["FAKE_LAUNCH_CONFIG"] = str(cfg)
        q = shlex.quote
        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(under))} >/dev/null
            cd {q(str(target))}
            {q(FLESH)} launch app limited
        """
        out = self.run_shell(script, cwd=target, env=run_env)
        self.assertEqual(out.returncode, 0, (out.stdout, out.stderr))
        events = read_blood_log(self.ws / "launch-events.log")
        starts = [e for e in events if e["event"] == "start" and e["entry"] == "app.talker.main"]
        self.assertEqual(len(starts), 3, starts)
        self.assertIn("respawning (attempt 1)", out.stdout)
        self.assertIn("respawning (attempt 2)", out.stdout)
        self.assertNotIn("respawning (attempt 3)", out.stdout)

        # Reset event log and test on_exit: ignore (nonzero failure ignored).
        (self.ws / "launch-events.log").unlink()
        (app / "launch" / "ignore.yaml").write_text(
            "nodes:\n"
            "  - name: talker\n"
            "    package: app\n"
            "    executable: talker\n"
            "    on_exit: ignore\n"
            "  - name: listener\n"
            "    package: app\n"
            "    executable: listener\n"
        )
        cfg2 = self.ws / "launch-ignore.json"
        cfg2.write_text(
            json.dumps(
                {
                    "app.talker.main": {"delay": 0.02, "code": 3},
                    "app.listener.main": {"delay": 0.25, "code": 0},
                }
            )
        )
        run_env2 = dict(env)
        run_env2["FAKE_LAUNCH_CONFIG"] = str(cfg2)
        out2 = self.run_shell(
            f"set -eu; {q(FLESH)} workspace add {q(str(under))} >/dev/null; cd {q(str(target))}; {q(FLESH)} launch app ignore",
            cwd=target,
            env=run_env2,
        )
        self.assertEqual(out2.returncode, 0, (out2.stdout, out2.stderr))
        events2 = read_blood_log(self.ws / "launch-events.log")
        terms = [e for e in events2 if e["event"] == "term"]
        self.assertEqual(terms, [])
        exits = {e["entry"] for e in events2 if e["event"] == "exit"}
        self.assertEqual(exits, {"app.talker.main", "app.listener.main"})

        # on_exit: shutdown with exit 0 stops a long-running sibling and exits 0.
        (self.ws / "launch-events.log").unlink()
        (app / "launch" / "shutdown.yaml").write_text(
            "nodes:\n"
            "  - name: talker\n"
            "    package: app\n"
            "    executable: talker\n"
            "    on_exit: shutdown\n"
            "  - name: listener\n"
            "    package: app\n"
            "    executable: listener\n"
        )
        cfg3 = self.ws / "launch-shutdown.json"
        cfg3.write_text(
            json.dumps(
                {
                    "app.talker.main": {"delay": 0.05, "code": 0},
                    "app.listener.main": {"delay": 30.0, "code": 0},
                }
            )
        )
        run_env3 = dict(env)
        run_env3["FAKE_LAUNCH_CONFIG"] = str(cfg3)
        out3 = self.run_shell(
            f"set -eu; {q(FLESH)} workspace add {q(str(under))} >/dev/null; cd {q(str(target))}; {q(FLESH)} launch app shutdown",
            cwd=target,
            env=run_env3,
        )
        self.assertEqual(out3.returncode, 0, (out3.stdout, out3.stderr))
        events3 = read_blood_log(self.ws / "launch-events.log")
        terms3 = {e["entry"] for e in events3 if e["event"] == "term"}
        self.assertIn("app.listener.main", terms3)

    def test_launch_v2_conditions_hooks_readiness_logs_policies_and_shutdown(self):
        target, app, under, blood_log, env = self._launch_fixture()
        # Richer boolean condition expressions on node and include enabled.
        (app / "launch" / "cond.yaml").write_text(
            "arguments:\n"
            "  mode: sim\n"
            "  extra: false\n"
            "nodes:\n"
            "  - name: talker\n"
            "    package: app\n"
            "    executable: talker\n"
            "    enabled: \"${mode} == sim and not ${extra}\"\n"
            "  - name: listener\n"
            "    package: app\n"
            "    executable: listener\n"
        )
        q = shlex.quote
        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(under))} >/dev/null
            cd {q(str(target))}
            {q(FLESH)} launch app cond --arg mode=sim --arg extra=false
        """
        out = self.run_shell(script, cwd=target, env=env)
        self.assertEqual(out.returncode, 0, (out.stdout, out.stderr))
        events = read_blood_log(self.ws / "launch-events.log")
        entries = {e["entry"] for e in events if e["event"] == "start"}
        self.assertEqual(entries, {"app.talker.main", "app.listener.main"})

        (self.ws / "launch-events.log").unlink()
        out = self.run_shell(
            script.replace("--arg extra=false", "--arg extra=true"), cwd=target, env=env
        )
        self.assertEqual(out.returncode, 0, (out.stdout, out.stderr))
        events = read_blood_log(self.ws / "launch-events.log")
        entries = {e["entry"] for e in events if e["event"] == "start"}
        self.assertEqual(entries, {"app.listener.main"})

        # Conditional include with false condition skips a missing file.
        (app / "launch" / "condinc.yaml").write_text(
            "arguments:\n"
            "  use_extra: false\n"
            "include:\n"
            "  - file: missing_include\n"
            "    enabled: \"${use_extra} == true\"\n"
            "nodes:\n"
            "  - package: app\n"
            "    executable: listener\n"
        )
        out = self.run_shell(
            f"set -eu; {q(FLESH)} workspace add {q(str(under))} >/dev/null; cd {q(str(target))}; {q(FLESH)} launch app condinc",
            cwd=target,
            env=env,
        )
        self.assertEqual(out.returncode, 0, (out.stdout, out.stderr))

        # Readiness hook, lifecycle hooks, log level and log file redirection.
        (self.ws / "launch-events.log").unlink()
        hook_log = self.ws / "hooks.log"
        app_log = app / "logs" / "talker.log"
        (app / "launch" / "hooks.yaml").write_text(
            """nodes:
  - name: talker
    package: app
    executable: talker
    readiness:
      log: READY-MARK
      timeout_ms: 1000
    log_level: warn
    log_file: logs/talker.log
    log_console: false
    hooks:
      on_start: 'echo start:$FLESH_EVENT:$FLESH_NODE >> "$HOOK_LOG"'
      on_ready: 'echo ready:$FLESH_EVENT:$FLESH_NODE >> "$HOOK_LOG"'
      on_exit: 'echo exit:$FLESH_EVENT:$FLESH_NODE:$FLESH_EXIT_CODE >> "$HOOK_LOG"'
"""
        )
        env_hooks = dict(env)
        env_hooks["HOOK_LOG"] = str(hook_log)
        cfg = self.ws / "launch-hooks.json"
        cfg.write_text(
            json.dumps(
                {
                    "app.talker.main": {
                        "delay": 0.3,
                        "lines": False,
                        "ready_line": "READY-MARK",
                        "emit": ["debug: hidden-dbg", "warn: shown-warn", "error: shown-err"],
                    }
                }
            )
        )
        env_hooks["FAKE_LAUNCH_CONFIG"] = str(cfg)
        out = self.run_shell(
            f"set -eu; {q(FLESH)} workspace add {q(str(under))} >/dev/null; cd {q(str(target))}; {q(FLESH)} launch app hooks",
            cwd=target,
            env=env_hooks,
        )
        self.assertEqual(out.returncode, 0, (out.stdout, out.stderr))
        self.assertIn("[talker] ready", out.stdout)
        self.assertNotIn("ready", out.stderr)
        self.assertNotIn("hidden-dbg", out.stdout)
        hooks_text = hook_log.read_text()
        self.assertIn("start:on_start:talker", hooks_text)
        self.assertIn("ready:on_ready:talker", hooks_text)
        self.assertIn("exit:on_exit:talker:0", hooks_text)
        self.assertTrue(app_log.exists(), out.stderr)
        log_text = app_log.read_text()
        self.assertIn("[talker] warn: shown-warn", log_text)
        self.assertIn("[talker] error: shown-err", log_text)
        self.assertNotIn("hidden-dbg", log_text)
        self.assertFalse(any("hidden-dbg" in line for line in out.stdout.splitlines()))

        # Readiness timeout stops the launch with a failure.
        (app / "launch" / "readytimeout.yaml").write_text(
            "nodes:\n"
            "  - name: talker\n"
            "    package: app\n"
            "    executable: talker\n"
            "    readiness:\n"
            "      log: NEVER-COMES\n"
            "      timeout_ms: 80\n"
            "    env:\n"
            "      FAKE_IGNORE_TERM: \"1\"\n"
            "    shutdown_timeout_ms: 60\n"
        )
        cfg_rt = self.ws / "launch-readytimeout.json"
        cfg_rt.write_text(json.dumps({"app.talker.main": {"delay": 30.0, "lines": False}}))
        env_rt = dict(env)
        env_rt["FAKE_LAUNCH_CONFIG"] = str(cfg_rt)
        out = self.run_shell(
            f"set -eu; {q(FLESH)} workspace add {q(str(under))} >/dev/null; cd {q(str(target))}; {q(FLESH)} launch app readytimeout",
            cwd=target,
            env=env_rt,
        )
        self.assertEqual(out.returncode, 1, (out.stdout, out.stderr))
        self.assertIn("readiness timeout", out.stdout)

        # Per-exit respawn policy: success respawns, failure does not.
        (self.ws / "launch-events.log").unlink()
        (app / "launch" / "respawnon.yaml").write_text(
            "nodes:\n"
            "  - name: talker\n"
            "    package: app\n"
            "    executable: talker\n"
            "    respawn: true\n"
            "    respawn_max: 1\n"
            "    respawn_on: success\n"
            "    respawn_delay_ms: 10\n"
        )
        cfg_ok = self.ws / "launch-respawnon.json"
        cfg_ok.write_text(json.dumps({"app.talker.main": {"delay": 0.01, "code": 0}}))
        env_ok = dict(env)
        env_ok["FAKE_LAUNCH_CONFIG"] = str(cfg_ok)
        out = self.run_shell(
            f"set -eu; {q(FLESH)} workspace add {q(str(under))} >/dev/null; cd {q(str(target))}; {q(FLESH)} launch app respawnon",
            cwd=target,
            env=env_ok,
        )
        self.assertEqual(out.returncode, 0, (out.stdout, out.stderr))
        starts = [e for e in read_blood_log(self.ws / "launch-events.log") if e["event"] == "start"]
        self.assertEqual(len(starts), 2)
        (self.ws / "launch-events.log").unlink()
        cfg_fail = self.ws / "launch-respawnon-fail.json"
        cfg_fail.write_text(json.dumps({"app.talker.main": {"delay": 0.01, "code": 2}}))
        env_fail = dict(env)
        env_fail["FAKE_LAUNCH_CONFIG"] = str(cfg_fail)
        out = self.run_shell(
            f"set -eu; {q(FLESH)} workspace add {q(str(under))} >/dev/null; cd {q(str(target))}; {q(FLESH)} launch app respawnon",
            cwd=target,
            env=env_fail,
        )
        self.assertEqual(out.returncode, 1, (out.stdout, out.stderr))
        starts = [e for e in read_blood_log(self.ws / "launch-events.log") if e["event"] == "start"]
        self.assertEqual(len(starts), 1)

        # Graceful shutdown window kills a TERM-ignoring node promptly.
        (app / "launch" / "shutdownwin.yaml").write_text(
            "shutdown_timeout_ms: 80\n"
            "nodes:\n"
            "  - name: talker\n"
            "    package: app\n"
            "    executable: talker\n"
            "    env:\n"
            "      FAKE_IGNORE_TERM: \"1\"\n"
        )
        cfg_sw = self.ws / "launch-shutdownwin.json"
        cfg_sw.write_text(json.dumps({"app.talker.main": {"delay": 30.0, "lines": False}}))
        env_sw = dict(env)
        env_sw["FAKE_LAUNCH_CONFIG"] = str(cfg_sw)
        run_env = self.shell_env()
        run_env.update(env_sw)
        proc = subprocess.Popen(
            [FLESH, "launch", "app", "shutdownwin"],
            cwd=target,
            env=run_env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            time.sleep(0.25)
            t0 = time.monotonic()
            proc.send_signal(signal.SIGINT)
            stdout, stderr = proc.communicate(timeout=1.5)
            dt = time.monotonic() - t0
            self.assertEqual(proc.returncode, 130, (stdout, stderr))
            self.assertLess(dt, 1.0)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()

    def test_launch_depends_on_gates_startup_on_readiness(self):
        target, app, under, blood_log, env = self._launch_fixture()
        (app / "launch" / "deps.yaml").write_text(
            """nodes:
  - name: listener
    package: app
    executable: listener
    depends_on: talker
  - name: talker
    package: app
    executable: talker
    readiness:
      log: READY-MARK
      timeout_ms: 2000
"""
        )
        cfg = self.ws / "launch-deps.json"
        cfg.write_text(
            json.dumps(
                {
                    "app.talker.main": {
                        "delay": 0.4,
                        "lines": False,
                        "ready_line": "READY-MARK",
                        "ready_delay": 0.15,
                    },
                    "app.listener.main": {"delay": 0.05, "lines": False},
                }
            )
        )
        env_deps = dict(env)
        env_deps["FAKE_LAUNCH_CONFIG"] = str(cfg)
        q = shlex.quote
        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(under))} >/dev/null
            cd {q(str(target))}
            {q(FLESH)} launch app deps
        """
        out = self.run_shell(script, cwd=target, env=env_deps)
        self.assertEqual(out.returncode, 0, (out.stdout, out.stderr))
        events = read_blood_log(self.ws / "launch-events.log")
        starts = [e for e in events if e["event"] == "start"]
        self.assertEqual([e["entry"] for e in starts], ["app.talker.main", "app.listener.main"])
        ready_events = [e for e in events if e["event"] == "ready"]
        self.assertEqual([e["entry"] for e in ready_events], ["app.talker.main"])
        self.assertLessEqual(starts[0]["time"], ready_events[0]["time"])
        self.assertLessEqual(ready_events[0]["time"], starts[1]["time"])
        self.assertIn("[listener] lifecycle: pending", out.stdout)
        self.assertIn("[talker] lifecycle: ready", out.stdout)
        self.assertIn("[listener] lifecycle: ready", out.stdout)
        self.assertIn("[talker] lifecycle: exited (code 0)", out.stdout)

    def test_launch_depends_on_validation_and_unready_dependency(self):
        target, app, under, blood_log, env = self._launch_fixture()
        launch_path = app / "launch" / "bad.yaml"
        cases = [
            (
                "nodes:\n"
                "  - name: a\n    package: app\n    executable: talker\n"
                "    depends_on: missing\n",
                "unknown node",
            ),
            (
                "nodes:\n"
                "  - name: a\n    package: app\n    executable: talker\n"
                "    depends_on: b\n"
                "  - name: b\n    package: app\n    executable: listener\n"
                "    depends_on: a\n",
                "cycle",
            ),
            (
                "nodes:\n"
                "  - name: a\n    package: app\n    executable: talker\n"
                "    depends_on: a\n",
                "cycle",
            ),
            (
                "nodes:\n"
                "  - name: worker\n    namespace: left\n    package: app\n"
                "    executable: talker\n"
                "  - name: worker\n    namespace: right\n    package: app\n"
                "    executable: listener\n"
                "  - name: consumer\n    package: app\n    executable: listener\n"
                "    depends_on: worker\n",
                "ambiguous",
            ),
            (
                "nodes:\n"
                "  - name: a\n    package: app\n    executable: talker\n"
                "    enabled: false\n"
                "  - name: b\n    package: app\n    executable: listener\n"
                "    depends_on: a\n",
                "unknown node",
            ),
            (
                "nodes:\n"
                "  - name: a\n    package: app\n    executable: talker\n"
                "    log_rotate_bytes: 100\n",
                "requires 'log_file'",
            ),
        ]
        for text, needle in cases:
            launch_path.write_text(text)
            for log_path in (blood_log, self.ws / "launch-events.log"):
                if log_path.exists():
                    log_path.unlink()
            out = run_cli(["launch", "app", "bad"], cwd=target, env=env)
            self.assertNotEqual(out.returncode, 0, (text, out.stdout, out.stderr))
            self.assertIn(needle.lower(), out.stderr.lower(), (text, out.stderr))
            self.assertFalse(blood_log.exists(), text)
            self.assertFalse((self.ws / "launch-events.log").exists(), text)

        # A dependency that exits without becoming ready stops the launch and
        # leaves dependents pending/unstarted.
        (app / "launch" / "unready.yaml").write_text(
            """nodes:
  - name: talker
    package: app
    executable: talker
    readiness:
      log: NEVER-READY
  - name: listener
    package: app
    executable: listener
    depends_on: talker
"""
        )
        cfg = self.ws / "launch-unready.json"
        cfg.write_text(
            json.dumps(
                {
                    "app.talker.main": {"delay": 0.02, "lines": False},
                    "app.listener.main": {"delay": 0.02, "lines": False},
                }
            )
        )
        env_unready = dict(env)
        env_unready["FAKE_LAUNCH_CONFIG"] = str(cfg)
        out = run_cli(["launch", "app", "unready"], cwd=target, env=env_unready)
        self.assertEqual(out.returncode, 1, (out.stdout, out.stderr))
        self.assertIn("failed before becoming ready", out.stdout)
        self.assertIn("[listener] lifecycle: pending", out.stdout)
        starts = [
            e["entry"]
            for e in read_blood_log(self.ws / "launch-events.log")
            if e["event"] == "start"
        ]
        self.assertEqual(starts, ["app.talker.main"])

    def test_launch_log_rotation_bounds_files(self):
        target, app, under, blood_log, env = self._launch_fixture()
        (app / "launch" / "rotate.yaml").write_text(
            """nodes:
  - name: talker
    package: app
    executable: talker
    log_file: logs/rotate.log
    log_rotate_bytes: 80
    log_rotate_keep: 2
    log_console: false
"""
        )
        lines = [f"warn: rotate-{i:02d}" for i in range(12)]
        cfg = self.ws / "launch-rotate.json"
        cfg.write_text(
            json.dumps(
                {
                    "app.talker.main": {
                        "delay": 0.0,
                        "lines": False,
                        "emit": lines,
                    }
                }
            )
        )
        env_rot = dict(env)
        env_rot["FAKE_LAUNCH_CONFIG"] = str(cfg)
        out = run_cli(["launch", "app", "rotate"], cwd=target, env=env_rot)
        self.assertEqual(out.returncode, 0, (out.stdout, out.stderr))
        logs = app / "logs"
        current = logs / "rotate.log"
        first = logs / "rotate.log.1"
        second = logs / "rotate.log.2"
        third = logs / "rotate.log.3"
        self.assertTrue(current.exists(), out.stderr)
        self.assertTrue(first.exists(), out.stderr)
        self.assertTrue(second.exists(), out.stderr)
        self.assertFalse(third.exists())
        current_lines = current.read_text().splitlines()
        self.assertTrue(current_lines)
        self.assertTrue(all(line.startswith("[talker] ") for line in current_lines))
        self.assertIn("rotate-11", current_lines[-1])
        self.assertNotIn("rotate-11", first.read_text())
        for line in lines:
            self.assertNotIn(f"[talker] {line}", out.stdout)

    def test_node_lifecycle_state_is_shown_and_validated(self):
        packets = [
            beacon_packet(811, 18511, 18512),
            metadata_packet(811, "degraded_node", version=7, lifecycle=3),
            beacon_packet(812, 18513, 18514),
            metadata_packet(812, "legacy_state_node", version=7, lifecycle=0),
            beacon_packet(813, 18515, 18516),
            metadata_packet(813, "invalid_state_node", version=7, lifecycle=9),
        ]
        with FakeDiscovery(packets):
            listed = run_cli(["node", "list", "--timeout-ms", "400"], cwd=self.ws)
            self.assertEqual(listed.returncode, 0, listed.stderr)
            self.assertIn("degraded_node", listed.stdout)
            self.assertIn("degraded", listed.stdout)
            self.assertIn("legacy_state_node", listed.stdout)
            self.assertIn("ready", listed.stdout)
            self.assertNotIn("invalid_state_node", listed.stdout)
            info = run_cli(
                ["node", "info", "degraded_node", "--timeout-ms", "400"],
                cwd=self.ws,
            )
            self.assertEqual(info.returncode, 0, info.stderr)
            self.assertIn("State", info.stdout)
            self.assertIn("degraded", info.stdout)

    def test_json_output_modes_for_inspection_commands(self):
        chat_id = fnv1a64("chatter") & 0xFFFFFFFF
        packets = [
            beacon_packet(921, 18601, 18602),
            metadata_packet(
                921,
                "json_node",
                params=[("rate_hz", 2, "10")],
                version=7,
                topics=[("chatter", chat_id, 1, 0x5555, True, False)],
                services=[("add_two_ints", 0x2222, 0x3333, "demo.AddTwoInts")],
                activity=[(0x2222, 0x3333, 5, 1, 922, 120, 500)],
                actions=[("fibonacci", 0x6666, 0x7777, "demo.Fibonacci")],
                action_clients=[("fib_client", 0x8888, 0x9999, "demo.FibClient")],
            ),
            beacon_packet(922, 18603, 18604),
            metadata_packet(
                922,
                "peer_node",
                version=7,
                topics=[("chatter", chat_id, 1, 0x5555, False, True)],
                clients=[("add_two_ints", 0x2222, 0x3333, "demo.AddTwoInts")],
                action_clients=[("fibonacci", 0x6666, 0x7777, "demo.Fibonacci")],
                lifecycle=3,
            ),
        ]
        with FakeDiscovery(packets):
            listed = run_cli(["node", "list", "--json", "--timeout-ms", "300"], cwd=self.ws)
            self.assertEqual(listed.returncode, 0, listed.stderr)
            nodes = json.loads(listed.stdout)
            self.assertEqual(len(nodes), 2)
            by_id = {n["id"]: n for n in nodes}
            self.assertEqual(by_id[921]["name"], "json_node")
            self.assertEqual(by_id[921]["lifecycle"], "ready")
            self.assertEqual(by_id[922]["lifecycle"], "degraded")

            info = run_cli(
                ["--json", "node", "info", "json_node", "--timeout-ms", "300"],
                cwd=self.ws,
            )
            self.assertEqual(info.returncode, 0, info.stderr)
            node_json = json.loads(info.stdout)
            self.assertEqual(node_json["id"], 921)
            self.assertEqual(node_json["topics"][0]["name"], "chatter")
            self.assertEqual(node_json["topics"][0]["schema_id"], 0x5555)
            self.assertEqual(node_json["params"][0]["name"], "rate_hz")
            self.assertEqual(node_json["params"][0]["value"], "10")
            self.assertEqual(node_json["services"][0]["name"], "add_two_ints")
            self.assertEqual(node_json["service_activity"][0]["calls"], 5)

            topics = run_cli(["topic", "list", "--json", "--timeout-ms", "300"], cwd=self.ws)
            self.assertEqual(topics.returncode, 0, topics.stderr)
            topic_list = json.loads(topics.stdout)
            self.assertEqual(topic_list[0]["name"], "chatter")
            self.assertEqual(topic_list[0]["publishers"], [921])
            self.assertEqual(topic_list[0]["subscribers"], [922])

            topic_info = run_cli(
                ["topic", "info", "chatter", "--json", "--timeout-ms", "300"],
                cwd=self.ws,
            )
            self.assertEqual(topic_info.returncode, 0, topic_info.stderr)
            tjson = json.loads(topic_info.stdout)
            self.assertEqual(tjson["schema_id"], 0x5555)
            self.assertEqual(tjson["publishers"], [921])
            self.assertEqual(tjson["subscribers"], [922])

            services = run_cli(["service", "list", "--json", "--timeout-ms", "300"], cwd=self.ws)
            self.assertEqual(services.returncode, 0, services.stderr)
            service_list = json.loads(services.stdout)
            self.assertEqual(service_list[0]["name"], "add_two_ints")
            self.assertEqual(service_list[0]["servers"], 1)
            self.assertEqual(service_list[0]["clients"], 1)
            self.assertEqual(service_list[0]["calls"], 5)

            service_info = run_cli(
                ["service", "info", "add_two_ints", "--json", "--timeout-ms", "300"],
                cwd=self.ws,
            )
            self.assertEqual(service_info.returncode, 0, service_info.stderr)
            sinfo = json.loads(service_info.stdout)
            self.assertEqual(sinfo["service_id"], 0x2222)
            self.assertEqual(sinfo["groups"][0]["servers"][0]["robot_id"], 921)
            self.assertEqual(sinfo["groups"][0]["servers"][0]["calls"], 5)
            self.assertEqual(sinfo["groups"][0]["clients"][0]["robot_id"], 922)

            service_type = run_cli(
                ["service", "type", "add_two_ints", "--json", "--timeout-ms", "300"],
                cwd=self.ws,
            )
            self.assertEqual(service_type.returncode, 0, service_type.stderr)
            self.assertEqual(json.loads(service_type.stdout)["type"], "demo.AddTwoInts")

            actions = run_cli(["action", "list", "--json", "--timeout-ms", "300"], cwd=self.ws)
            self.assertEqual(actions.returncode, 0, actions.stderr)
            action_list = json.loads(actions.stdout)
            group = next(g for g in action_list if g["name"] == "fibonacci")
            self.assertEqual(group["servers"], 1)
            self.assertEqual(group["clients"], 1)

            action_info = run_cli(
                ["action", "info", "fibonacci", "--json", "--timeout-ms", "300"],
                cwd=self.ws,
            )
            self.assertEqual(action_info.returncode, 0, action_info.stderr)
            ainfo = json.loads(action_info.stdout)
            self.assertEqual(ainfo["action_id"], 0x6666)
            self.assertEqual(ainfo["groups"][0]["servers"][0]["robot_id"], 921)

            plist = run_cli(
                ["param", "list", "json_node", "--json", "--timeout-ms", "300"],
                cwd=self.ws,
            )
            self.assertEqual(plist.returncode, 0, plist.stderr)
            self.assertEqual(json.loads(plist.stdout)[0]["name"], "rate_hz")
            self.assertEqual(json.loads(plist.stdout)[0]["type"], "u64")
            pdump = run_cli(
                ["param", "dump", "json_node", "--json", "--timeout-ms", "300"],
                cwd=self.ws,
            )
            self.assertEqual(pdump.returncode, 0, pdump.stderr)
            self.assertEqual(json.loads(pdump.stdout)[0]["value"], "10")
            pget = run_cli(
                ["param", "get", "json_node", "rate_hz", "--json", "--timeout-ms", "300"],
                cwd=self.ws,
            )
            self.assertEqual(pget.returncode, 0, pget.stderr)
            self.assertEqual(json.loads(pget.stdout)["value"], "10")

        launch_dir = self.ws / "demo" / "launch"
        launch_dir.mkdir(exist_ok=True)
        (launch_dir / "jsonlaunch.yaml").write_text(
            "description: json launch\nnodes:\n  - package: demo\n    executable: talker\n"
        )
        launches = run_cli(["launch", "list", "--json"], cwd=self.ws)
        self.assertEqual(launches.returncode, 0, launches.stderr)
        entries = json.loads(launches.stdout)
        self.assertTrue(any(e["name"] == "jsonlaunch.yaml" and e["description"] == "json launch" for e in entries))

    def test_doctor_graph_and_metrics_diagnostics(self):
        service_id = 0x2222
        service_schema = 0x3333
        action_id = 0x6666
        action_schema = 0x7777
        chatter_id = fnv1a64("chatter") & 0xFFFFFFFF
        packets = [
            beacon_packet(931, 18611, 18612),
            metadata_packet(
                931,
                "talker",
                version=7,
                topics=[("chatter", chatter_id, 1, 0x5555, True, False)],
                services=[("add_two_ints", service_id, service_schema, "demo.AddTwoInts")],
                activity=[(service_id, service_schema, 5, 1, 932, 100, 400)],
                actions=[("fibonacci", action_id, action_schema, "demo.Fibonacci")],
                action_activity=[(action_id, action_schema, 3, 7, 1, 932)],
                action_goals=[(action_id, action_schema, 99, 932, 1, 250)],
            ),
            beacon_packet(932, 18613, 18614),
            metadata_packet(
                932,
                "listener",
                version=7,
                topics=[("chatter", chatter_id, 1, 0x5555, False, True)],
                services=[("add_two_ints", service_id, service_schema, "demo.AddTwoInts")],
                clients=[("add_two_ints", service_id, service_schema, "demo.AddTwoInts")],
                client_activity=[(service_id, service_schema, 4, 3, 1, 0, 0)],
                actions=[("fibonacci", action_id, action_schema, "demo.Fibonacci")],
                action_clients=[("fibonacci", action_id, action_schema, "demo.Fibonacci")],
                action_client_activity=[(action_id, action_schema, 2, 2, 0, 0, 0, 120, 300)],
            ),
        ]
        with FakeDiscovery(packets):
            doc = run_cli(["doctor", "--json", "--timeout-ms", "300"], cwd=self.ws)
            self.assertEqual(doc.returncode, 0, (doc.stdout, doc.stderr))
            doc_json = json.loads(doc.stdout)
            self.assertTrue(doc_json["ok"])
            self.assertEqual(doc_json["errors"], 0)
            self.assertEqual(doc_json["warnings"], 0)
            self.assertEqual(doc_json["node_count"], 2)
            statuses = {c["name"]: c["status"] for c in doc_json["checks"]}
            self.assertEqual(statuses["lifecycle"], "ok")
            self.assertEqual(statuses["schemas"], "ok")

            human = run_cli(["doctor", "--timeout-ms", "300"], cwd=self.ws)
            self.assertEqual(human.returncode, 0, human.stderr)
            self.assertIn("2 active node(s)", human.stdout)
            self.assertIn("doctor:", human.stdout)

            graph = run_cli(["graph", "--json", "--timeout-ms", "300"], cwd=self.ws)
            self.assertEqual(graph.returncode, 0, graph.stderr)
            gjson = json.loads(graph.stdout)
            self.assertEqual(len(gjson["nodes"]), 2)
            kinds = {(e["kind"], e["name"], e["from"], e["to"]) for e in gjson["edges"]}
            self.assertIn(("topic", "chatter", 931, 932), kinds)
            self.assertIn(("service", "add_two_ints", 932, 931), kinds)
            self.assertIn(("action", "fibonacci", 932, 931), kinds)
            humans_graph = run_cli(["graph", "--timeout-ms", "300"], cwd=self.ws)
            self.assertEqual(humans_graph.returncode, 0, humans_graph.stderr)
            for needle in ("chatter", "add_two_ints", "fibonacci", "topic", "service", "action"):
                self.assertIn(needle, humans_graph.stdout)

            metrics = run_cli(["metrics", "--json", "--timeout-ms", "300"], cwd=self.ws)
            self.assertEqual(metrics.returncode, 0, metrics.stderr)
            mjson = json.loads(metrics.stdout)
            self.assertEqual(mjson["node_count"], 2)
            self.assertEqual(mjson["lifecycle"]["ready"], 2)
            self.assertEqual(mjson["services"]["servers"], 2)
            self.assertEqual(mjson["services"]["clients"], 1)
            self.assertEqual(mjson["services"]["calls"], 5)
            self.assertEqual(mjson["services"]["retries"], 1)
            self.assertEqual(mjson["services"]["attempts"], 4)
            self.assertEqual(mjson["actions"]["servers"], 2)
            self.assertEqual(mjson["actions"]["clients"], 1)
            self.assertEqual(mjson["actions"]["goals"], 3)
            self.assertEqual(mjson["actions"]["feedbacks"], 7)
            self.assertEqual(mjson["actions"]["active_goals"], 1)
            self.assertEqual(mjson["actions"]["attempts"], 2)
            hmetrics = run_cli(["metrics", "--timeout-ms", "300"], cwd=self.ws)
            self.assertEqual(hmetrics.returncode, 0, hmetrics.stderr)
            self.assertIn("calls=5", hmetrics.stdout)
            self.assertIn("goals=3", hmetrics.stdout)

        # Degraded lifecycle, duplicate names and a schema conflict are reported.
        bad_packets = [
            beacon_packet(941, 18621, 18622),
            metadata_packet(
                941,
                "dup",
                version=7,
                topics=[("chatter", chatter_id, 1, 0x5555, True, False)],
                lifecycle=3,
            ),
            beacon_packet(942, 18623, 18624),
            metadata_packet(
                942,
                "dup",
                version=7,
                topics=[("chatter", chatter_id, 1, 0x9999, True, False)],
            ),
        ]
        with FakeDiscovery(bad_packets):
            bad = run_cli(["doctor", "--json", "--timeout-ms", "300"], cwd=self.ws)
            self.assertEqual(bad.returncode, 1, (bad.stdout, bad.stderr))
            bad_json = json.loads(bad.stdout)
            self.assertFalse(bad_json["ok"])
            self.assertGreaterEqual(bad_json["errors"], 1)
            self.assertGreaterEqual(bad_json["warnings"], 2)
            by_name = {c["name"]: c for c in bad_json["checks"]}
            self.assertEqual(by_name["schemas"]["status"], "error")
            self.assertIn("schema conflict", by_name["schemas"]["message"])
            self.assertEqual(by_name["lifecycle"]["status"], "warn")
            self.assertEqual(by_name["names"]["status"], "warn")

    def test_launch_completion_candidates(self):
        app = self.ws / "demo"
        (app / "launch").mkdir()
        (app / "launch" / "demo.yaml").write_text(
            "nodes:\n  - package: demo\n    executable: talker\n"
        )
        top = run_cli(["__complete", "launch", ""], cwd=self.ws)
        self.assertEqual(top.returncode, 0, top.stderr)
        self.assertIn("list", top.stdout.splitlines())
        self.assertIn("demo", top.stdout.splitlines())
        partial = run_cli(["__complete", "launch", "de"], cwd=self.ws)
        self.assertEqual(partial.returncode, 0, partial.stderr)
        self.assertIn("demo", partial.stdout.splitlines())
        pkg = run_cli(["__complete", "launch", "demo", ""], cwd=self.ws)
        self.assertEqual(pkg.returncode, 0, pkg.stderr)
        self.assertIn("demo", pkg.stdout.splitlines())
        flags = run_cli(["__complete", "launch", "--"], cwd=self.ws)
        self.assertEqual(flags.returncode, 0, flags.stderr)
        self.assertIn("--release", flags.stdout.splitlines())
        self.assertIn("--arg", flags.stdout.splitlines())
        list_pkg = run_cli(["__complete", "launch", "list", ""], cwd=self.ws)
        self.assertEqual(list_pkg.returncode, 0, list_pkg.stderr)
        self.assertIn("demo", list_pkg.stdout.splitlines())

    def test_service_completion_and_v3_metadata_cache(self):
        runtime = self.ws / "runtime"
        runtime.mkdir()
        services = self.ws / "demo" / "services"
        services.mkdir()
        (services / "AddTwoInts.srv").write_text("int64 a\nint64 b\n---\nint64 sum\n")
        service_name = "add_two_ints"
        service_id = fnv1a64(service_name) & 0xFFFFFFFF
        topic_name = "v3_topic"
        topic_id = fnv1a64(topic_name) & 0xFFFFFFFF
        packets = [
            beacon_packet(7777, 18000, 18001),
            metadata_packet(
                7777,
                "v3_node",
                params=[("rate", 2, "5")],
                version=3,
                topics=[(topic_name, topic_id, 2, 0x2222, True, False)],
                services=[(service_name, service_id, 0x1111, "demo.AddTwoInts")],
            ),
        ]
        with FakeDiscovery(packets):
            top = run_cli(
                ["__complete", "service", ""],
                cwd=self.ws,
                env={"XDG_RUNTIME_DIR": str(runtime)},
            )
            self.assertEqual(top.returncode, 0, top.stderr)
            subs = top.stdout.splitlines()
            for expected in ("list", "type", "info", "call", "help"):
                self.assertIn(expected, subs)

            active = run_cli(
                ["__complete", "service", "type", ""],
                cwd=self.ws,
                env={"XDG_RUNTIME_DIR": str(runtime)},
            )
            self.assertEqual(active.returncode, 0, active.stderr)
            self.assertIn(service_name, active.stdout.splitlines())

            call_active = run_cli(
                ["__complete", "service", "call", ""],
                cwd=self.ws,
                env={"XDG_RUNTIME_DIR": str(runtime)},
            )
            self.assertEqual(call_active.returncode, 0, call_active.stderr)
            self.assertIn(service_name, call_active.stdout.splitlines())

            topic_active = run_cli(
                ["__complete", "topic", "info", ""],
                cwd=self.ws,
                env={"XDG_RUNTIME_DIR": str(runtime)},
            )
            self.assertEqual(topic_active.returncode, 0, topic_active.stderr)
            self.assertIn(topic_name, topic_active.stdout.splitlines())

            param_active = run_cli(
                ["__complete", "param", "get", "7777", ""],
                cwd=self.ws,
                env={"XDG_RUNTIME_DIR": str(runtime)},
            )
            self.assertEqual(param_active.returncode, 0, param_active.stderr)
            self.assertIn("rate", param_active.stdout.splitlines())

        # Cache still supplies active service names without discovery.
        cached = run_cli(
            ["__complete", "service", "info", ""],
            cwd=self.ws,
            env={"XDG_RUNTIME_DIR": str(runtime)},
        )
        self.assertEqual(cached.returncode, 0, cached.stderr)
        self.assertIn(service_name, cached.stdout.splitlines())

        local_types = run_cli(
            ["__complete", "service", "call", service_name, ""],
            cwd=self.ws,
            env={"XDG_RUNTIME_DIR": str(runtime)},
        )
        self.assertEqual(local_types.returncode, 0, local_types.stderr)
        self.assertIn("demo.AddTwoInts", local_types.stdout.splitlines())

        flags = run_cli(
            ["__complete", "service", "type", "--"],
            cwd=self.ws,
            env={"XDG_RUNTIME_DIR": str(runtime)},
        )
        self.assertEqual(flags.returncode, 0, flags.stderr)
        self.assertIn("--timeout-ms", flags.stdout.splitlines())

    def test_service_list_type_and_info_grouping(self):
        runtime = self.ws / "runtime"
        runtime.mkdir()
        add_id = fnv1a64("add_two_ints") & 0xFFFFFFFF
        conflict_id = fnv1a64("schema_conflict") & 0xFFFFFFFF
        packets = [
            beacon_packet(101, 18101, 18102),
            metadata_packet(
                101,
                "server_a",
                version=3,
                services=[
                    ("add_two_ints", add_id, 0x1111, "demo.AddTwoInts"),
                    ("schema_conflict", conflict_id, 0x4444, "demo.SameType"),
                ],
            ),
            beacon_packet(102, 18103, 18104),
            metadata_packet(
                102,
                "server_b",
                version=3,
                services=[("schema_conflict", conflict_id, 0x5555, "demo.SameType")],
            ),
            beacon_packet(103, 18105, 18106),
            metadata_packet(
                103,
                "server_c",
                version=3,
                services=[("add_two_ints", add_id, 0x3333, "other.AddTwoInts")],
            ),
        ]
        with FakeDiscovery(packets):
            listed = run_cli(
                ["service", "list", "--timeout-ms", "500"],
                cwd=self.ws,
                env={"XDG_RUNTIME_DIR": str(runtime)},
            )
            self.assertEqual(listed.returncode, 0, listed.stderr)
            self.assertIn("SERVICE", listed.stdout)
            self.assertIn("TYPE", listed.stdout)
            self.assertIn("SCHEMA", listed.stdout)
            self.assertIn("SERVERS", listed.stdout)
            self.assertIn("add_two_ints", listed.stdout)
            self.assertIn("demo.AddTwoInts", listed.stdout)
            self.assertIn("other.AddTwoInts", listed.stdout)
            self.assertIn("0x0000000000001111", listed.stdout)
            self.assertIn("0x0000000000003333", listed.stdout)
            lines = [l for l in listed.stdout.splitlines() if "add_two_ints" in l]
            self.assertEqual(len(lines), 2, listed.stdout)

            multi = run_cli(
                ["service", "type", "add_two_ints", "--timeout-ms", "500"],
                cwd=self.ws,
                env={"XDG_RUNTIME_DIR": str(runtime)},
            )
            self.assertEqual(multi.returncode, 1)
            self.assertIn("multiple types", multi.stderr)
            self.assertIn("demo.AddTwoInts", multi.stderr)
            self.assertIn("other.AddTwoInts", multi.stderr)

            one = run_cli(
                ["service", "type", "schema_conflict", "--timeout-ms", "500"],
                cwd=self.ws,
                env={"XDG_RUNTIME_DIR": str(runtime)},
            )
            self.assertEqual(one.returncode, 0, one.stderr)
            self.assertEqual(one.stdout.strip(), "demo.SameType")

            info = run_cli(
                ["service", "info", "schema_conflict", "--timeout-ms", "500"],
                cwd=self.ws,
                env={"XDG_RUNTIME_DIR": str(runtime)},
            )
            self.assertEqual(info.returncode, 0, info.stderr)
            self.assertIn("demo.SameType", info.stdout)
            self.assertIn("0x0000000000004444", info.stdout)
            self.assertIn("0x0000000000005555", info.stdout)
            self.assertIn("server_a", info.stdout)
            self.assertIn("server_b", info.stdout)
            self.assertIn("18101", info.stdout)
            self.assertIn("18103", info.stdout)

            missing_type = run_cli(
                ["service", "type", "absent", "--timeout-ms", "100"],
                cwd=self.ws,
                env={"XDG_RUNTIME_DIR": str(runtime)},
            )
            self.assertEqual(missing_type.returncode, 1)
            missing_info = run_cli(
                ["service", "info", "absent", "--timeout-ms", "100"],
                cwd=self.ws,
                env={"XDG_RUNTIME_DIR": str(runtime)},
            )
            self.assertEqual(missing_info.returncode, 1)
        empty = run_cli(
            ["service", "list", "--timeout-ms", "100"],
            cwd=self.ws,
            env={"XDG_RUNTIME_DIR": str(runtime)},
        )
        self.assertEqual(empty.returncode, 0, empty.stderr)
        self.assertIn("No active services found", empty.stdout)

    def test_service_visibility_shows_clients_and_activity(self):
        runtime = self.ws / "runtime"
        runtime.mkdir()
        add_id = fnv1a64("add_two_ints") & 0xFFFFFFFF
        only_id = fnv1a64("client_only_svc") & 0xFFFFFFFF
        add_schema = 0x1111
        only_schema = 0x2222
        packets = [
            beacon_packet(201, 18201, 18202),
            metadata_packet(
                201,
                "server_node",
                version=4,
                services=[("add_two_ints", add_id, add_schema, "demo.AddTwoInts")],
                activity=[(add_id, add_schema, 3, 1, 202)],
            ),
            beacon_packet(202, 18203, 18204),
            metadata_packet(
                202,
                "client_node",
                version=4,
                clients=[
                    ("add_two_ints", add_id, add_schema, "demo.AddTwoInts"),
                    ("client_only_svc", only_id, only_schema, "demo.ClientOnly"),
                ],
            ),
        ]
        with FakeDiscovery(packets):
            listed = run_cli(
                ["service", "list", "--timeout-ms", "500"],
                cwd=self.ws,
                env={"XDG_RUNTIME_DIR": str(runtime)},
            )
            self.assertEqual(listed.returncode, 0, listed.stderr)
            self.assertIn("SERVERS", listed.stdout)
            self.assertIn("CLIENTS", listed.stdout)
            self.assertIn("CALLS", listed.stdout)
            rows = [l for l in listed.stdout.splitlines() if "add_two_ints" in l]
            self.assertEqual(len(rows), 1, listed.stdout)
            self.assertRegex(rows[0], r"add_two_ints\s+demo\.AddTwoInts\s+0x0*1111\s+1\s+1\s+3")
            only_rows = [l for l in listed.stdout.splitlines() if "client_only_svc" in l]
            self.assertEqual(len(only_rows), 1, listed.stdout)
            self.assertRegex(only_rows[0], r"client_only_svc\s+demo\.ClientOnly\s+0x0*2222\s+0\s+1\s+0")

            info = run_cli(
                ["service", "info", "add_two_ints", "--timeout-ms", "500"],
                cwd=self.ws,
                env={"XDG_RUNTIME_DIR": str(runtime)},
            )
            self.assertEqual(info.returncode, 0, info.stderr)
            self.assertIn("server_node", info.stdout)
            self.assertIn("client_node", info.stdout)
            self.assertIn("calls=3", info.stdout)
            self.assertIn("retries=1", info.stdout)
            self.assertIn("last_client=client_node (id=202)", info.stdout)
            self.assertIn("Clients", info.stdout)

            only = run_cli(
                ["service", "info", "client_only_svc", "--timeout-ms", "500"],
                cwd=self.ws,
                env={"XDG_RUNTIME_DIR": str(runtime)},
            )
            self.assertEqual(only.returncode, 0, only.stderr)
            self.assertRegex(only.stdout, r"Servers:\s+0")
            self.assertRegex(only.stdout, r"Clients:\s+1")
            self.assertIn("client_node", only.stdout)

            comp = run_cli(
                ["__complete", "service", "info", ""],
                cwd=self.ws,
                env={"XDG_RUNTIME_DIR": str(runtime)},
            )
            self.assertEqual(comp.returncode, 0, comp.stderr)
            self.assertIn("client_only_svc", comp.stdout.splitlines())

    def test_service_call_encodes_json_and_decodes_response(self):
        runtime = self.ws / "runtime"
        runtime.mkdir()
        services = self.ws / "demo" / "services"
        services.mkdir()
        (services / "AddTwoInts.srv").write_text("int64 a\nint64 b\n---\nint64 sum\n")
        schema_id = fnv1a64("demo.AddTwoInts{request:a:i64;b:i64;response:sum:i64;}")

        def add_handler(req: bytes):
            a, pos = read_varint(req, 0)
            b, pos = read_varint(req, pos)
            a = zigzag_decode(a)
            b = zigzag_decode(b)
            return push_varint(zigzag_encode(a + b))

        service_id = fnv1a64("add_two_ints") & 0xFFFFFFFF
        with FakeServiceResponder(601, add_handler) as responder:
            packets = [
                beacon_packet(601, responder.port, 18112),
                metadata_packet(
                    601,
                    "math",
                    version=3,
                    services=[("add_two_ints", service_id, schema_id, "demo.AddTwoInts")],
                ),
            ]
            with FakeDiscovery(packets):
                ok = run_cli(
                    ["service", "call", "add_two_ints", "demo.AddTwoInts", '{"a": 2, "b": 3}', "--timeout-ms", "1000"],
                    cwd=self.ws,
                    env={"XDG_RUNTIME_DIR": str(runtime)},
                )
                self.assertEqual(ok.returncode, 0, ok.stderr)
                self.assertEqual(ok.stdout.strip(), "sum: 5")
                self.assertGreaterEqual(len(responder.calls), 1)
                self.assertEqual(responder.calls[0][1], schema_id)

                bad_json = run_cli(
                    ["service", "call", "add_two_ints", "demo.AddTwoInts", "{bad", "--timeout-ms", "1000"],
                    cwd=self.ws,
                    env={"XDG_RUNTIME_DIR": str(runtime)},
                )
                self.assertEqual(bad_json.returncode, 1)
                self.assertIn("JSON", bad_json.stderr.upper())

                unknown_type = run_cli(
                    ["service", "call", "add_two_ints", "demo.Missing", '{"a": 1, "b": 2}'],
                    cwd=self.ws,
                    env={"XDG_RUNTIME_DIR": str(runtime)},
                )
                self.assertEqual(unknown_type.returncode, 1)
                self.assertIn("not found", unknown_type.stderr)

                usage = run_cli(["service", "call", "add_two_ints"], cwd=self.ws)
                self.assertEqual(usage.returncode, 2)
                unknown_opt = run_cli(
                    ["service", "call", "add_two_ints", "demo.AddTwoInts", "{}", "--nope"],
                    cwd=self.ws,
                )
                self.assertEqual(unknown_opt.returncode, 2)

        with FakeServiceResponder(602, add_handler) as responder:
            packets = [
                beacon_packet(602, responder.port, 18114),
                metadata_packet(
                    602,
                    "math",
                    version=3,
                    services=[("add_two_ints", service_id, 0xDEADBEEF, "demo.AddTwoInts")],
                ),
            ]
            with FakeDiscovery(packets):
                mismatch = run_cli(
                    ["service", "call", "add_two_ints", "demo.AddTwoInts", '{"a": 1, "b": 1}', "--timeout-ms", "600"],
                    cwd=self.ws,
                    env={"XDG_RUNTIME_DIR": str(runtime)},
                )
                self.assertEqual(mismatch.returncode, 1)
                self.assertIn("schema mismatch", mismatch.stderr.lower())

        with FakeServiceResponder(603, lambda req: None) as responder:
            packets = [
                beacon_packet(603, responder.port, 18116),
                metadata_packet(
                    603,
                    "slow",
                    version=3,
                    services=[("add_two_ints", service_id, schema_id, "demo.AddTwoInts")],
                ),
            ]
            with FakeDiscovery(packets):
                timed_out = run_cli(
                    ["service", "call", "add_two_ints", "demo.AddTwoInts", '{"a": 1, "b": 1}', "--timeout-ms", "250"],
                    cwd=self.ws,
                    env={"XDG_RUNTIME_DIR": str(runtime)},
                )
                self.assertEqual(timed_out.returncode, 1)
                self.assertIn("timed out", timed_out.stderr.lower())

        no_server = run_cli(
            ["service", "call", "add_two_ints", "demo.AddTwoInts", '{"a": 1, "b": 1}', "--timeout-ms", "150"],
            cwd=self.ws,
            env={"XDG_RUNTIME_DIR": str(runtime)},
        )
        self.assertEqual(no_server.returncode, 1)
        self.assertIn("no server", no_server.stderr.lower())

    def test_service_call_peer_skips_discovery(self):
        services = self.ws / "demo" / "services"
        services.mkdir(parents=True)
        (services / "AddTwoInts.srv").write_text("int64 a\nint64 b\n---\nint64 sum\n")
        schema_id = fnv1a64("demo.AddTwoInts{request:a:i64;b:i64;response:sum:i64;}")

        def add_handler(req: bytes):
            a, pos = read_varint(req, 0)
            b, pos = read_varint(req, pos)
            return push_varint(zigzag_encode(zigzag_decode(a) + zigzag_decode(b)))

        with FakeServiceResponder(611, add_handler) as responder:
            ok = run_cli(
                [
                    "service",
                    "call",
                    "add_two_ints",
                    "demo.AddTwoInts",
                    '{"a": 4, "b": 5}',
                    "--peer",
                    f"127.0.0.1:{responder.port}",
                    "--timeout-ms",
                    "1000",
                ],
                cwd=self.ws,
            )
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertEqual(ok.stdout.strip(), "sum: 9")
            self.assertEqual(responder.calls[0][1], schema_id)

        bad_peer = run_cli(
            ["service", "call", "add_two_ints", "demo.AddTwoInts", "{}", "--peer", "nope"],
            cwd=self.ws,
        )
        self.assertEqual(bad_peer.returncode, 2)
        missing_peer = run_cli(
            ["service", "call", "add_two_ints", "demo.AddTwoInts", "{}", "--peer"],
            cwd=self.ws,
        )
        self.assertEqual(missing_peer.returncode, 2)

    def test_service_call_handles_strings_and_empty_responses(self):
        runtime = self.ws / "runtime"
        runtime.mkdir()
        services = self.ws / "demo" / "services"
        services.mkdir()
        (services / "Echo.srv").write_text("string name\n---\nstring greeting\n")
        (services / "SetFlag.srv").write_text("int64 flag\n---\n")
        echo_schema = fnv1a64("demo.Echo{request:name:str;response:greeting:str;}")
        flag_schema = fnv1a64("demo.SetFlag{request:flag:i64;response:}")

        def echo_handler(req: bytes):
            n, pos = read_varint(req, 0)
            name = req[pos:pos + n].decode("utf-8")
            out = ("hi " + name).encode("utf-8")
            return push_varint(len(out)) + out

        def flag_handler(req: bytes):
            v, pos = read_varint(req, 0)
            self.assertEqual(zigzag_decode(v), 7)
            self.assertEqual(pos, len(req))
            return b""

        # One responder socket handles both services if their metadata names map
        # to different schema ids; use two sequential fixtures for simplicity.
        echo_id = fnv1a64("echo") & 0xFFFFFFFF
        with FakeServiceResponder(604, echo_handler) as responder:
            packets = [
                beacon_packet(604, responder.port, 18118),
                metadata_packet(
                    604,
                    "echo_node",
                    version=3,
                    services=[("echo", echo_id, echo_schema, "demo.Echo")],
                ),
            ]
            with FakeDiscovery(packets):
                out = run_cli(
                    ["service", "call", "echo", "demo.Echo", '{"name": "bob"}', "--timeout-ms", "1000"],
                    cwd=self.ws,
                    env={"XDG_RUNTIME_DIR": str(runtime)},
                )
                self.assertEqual(out.returncode, 0, out.stderr)
                self.assertEqual(out.stdout.strip(), 'greeting: "hi bob"')

        flag_id = fnv1a64("set_flag") & 0xFFFFFFFF
        with FakeServiceResponder(605, flag_handler) as responder:
            packets = [
                beacon_packet(605, responder.port, 18120),
                metadata_packet(
                    605,
                    "flag_node",
                    version=3,
                    services=[("set_flag", flag_id, flag_schema, "demo.SetFlag")],
                ),
            ]
            with FakeDiscovery(packets):
                out = run_cli(
                    ["service", "call", "set_flag", "demo.SetFlag", '{"flag": 7}', "--timeout-ms", "1000"],
                    cwd=self.ws,
                    env={"XDG_RUNTIME_DIR": str(runtime)},
                )
                self.assertEqual(out.returncode, 0, out.stderr)
                self.assertEqual(out.stdout, "")
                self.assertGreaterEqual(len(responder.calls), 1)

    def test_service_call_fragments_large_payloads(self):
        svc_dir = self.ws / "demo" / "services"
        svc_dir.mkdir()
        (svc_dir / "Big.srv").write_text("string data\n---\nstring data\n")
        service_name = "big_echo"
        service_id = fnv1a64(service_name) & 0xFFFFFFFF
        schema = fnv1a64("demo.Big{request:data:str;response:data:str;}")
        big = "x" * 70000

        def handler(req):
            n = read_varint(req, 0)[0]
            got = req[read_varint(req, 0)[1] :][:n].decode("utf-8")
            assert got == big
            encoded = big.encode("utf-8")
            return push_varint(len(encoded)) + encoded

        with FakeServiceResponder(9310, handler) as responder:
            packets = [
                beacon_packet(9310, responder.port, responder.port + 1),
                metadata_packet(
                    9310,
                    "big_node",
                    version=6,
                    services=[(service_name, service_id, schema, "demo.Big")],
                ),
            ]
            with FakeDiscovery(packets):
                out = run_cli(
                    [
                        "service",
                        "call",
                        service_name,
                        "demo.Big",
                        json.dumps({"data": big}),
                        "--timeout-ms",
                        "4000",
                    ],
                    cwd=self.ws,
                )
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("data:", out.stdout)
        self.assertIn("x" * 1000, out.stdout)
        self.assertEqual(len(responder.calls), 1)
        self.assertGreater(len(responder.calls[0][3]), 70000)
        deadline = time.monotonic() + 1.0
        while not responder.acks and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(responder.acks, "CLI did not ACK fragmented response")
        ack_payload = responder.acks[0]
        self.assertEqual(ack_payload[0], 0x7E)
        self.assertEqual(struct.unpack_from("<Q", ack_payload, 1)[0], responder.calls[0][2])
        self.assertEqual(struct.unpack_from("<Q", ack_payload, 9)[0], schema)

    def test_action_call_fragments_goal_feedback_and_result(self):
        act_dir = self.ws / "demo" / "actions"
        act_dir.mkdir()
        (act_dir / "Big.action").write_text("string data\n---\nstring data\n---\nstring data\n")
        action_name = "big_action"
        action_id = fnv1a64(action_name) & 0xFFFFFFFF
        action_schema = fnv1a64(
            "demo.Big{goal:data:str;result:data:str;feedback:data:str;}"
        )
        feedback_schema = fnv1a64("demo.BigFeedback{data:str;}")
        big = "z" * 70000
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        sock.bind(("0.0.0.0", 0))
        port = sock.getsockname()[1]
        sock.settimeout(0.05)
        stop = threading.Event()
        seen = {"goal": None, "feedback": False, "result": False, "acks": []}

        def encode_str(text):
            raw = text.encode("utf-8")
            return push_varint(len(raw)) + raw

        def decode_str(data):
            n, pos = read_varint(data, 0)
            return data[pos : pos + n].decode("utf-8")

        def run_server():
            fragments = {}
            while not stop.is_set():
                try:
                    data, addr = sock.recvfrom(65535)
                except socket.timeout:
                    continue
                except OSError:
                    break
                parsed = decode_service_frame_packet(data)
                if parsed is None:
                    continue
                sender, topic_id, schema_id, seq, payload = parsed
                if not payload:
                    continue
                if payload[0] == 0x7E:
                    seen["acks"].append(payload)
                    continue
                if payload[0] == 0x7F:
                    msg_id, offset, total = struct.unpack_from("<QII", payload, 1)
                    key = (sender, topic_id, schema_id, seq, msg_id)
                    if key not in fragments:
                        fragments[key] = [bytearray(total), set()]
                    state = fragments[key]
                    state[0][offset : offset + len(payload) - 17] = payload[17:]
                    state[1].add(offset // (60000 - 17))
                    total_chunks = (total + (60000 - 17) - 1) // (60000 - 17)
                    if len(state[1]) != total_chunks:
                        continue
                    payload = bytes(state[0])
                    fragments.pop(key, None)
                if len(payload) < 2 or payload[0] != 1:
                    continue
                req = payload[1:]
                seen["goal"] = decode_str(req)
                send_fragmented_service_frame(
                    sock,
                    9410,
                    topic_id,
                    feedback_schema,
                    seq,
                    b"\x03" + encode_str(big),
                    11,
                    addr,
                )
                seen["feedback"] = True
                send_fragmented_service_frame(
                    sock,
                    9410,
                    topic_id,
                    action_schema,
                    seq,
                    b"\x04\x01" + encode_str(big),
                    12,
                    addr,
                )
                seen["result"] = True

        thread = threading.Thread(target=run_server, daemon=True)
        thread.start()
        try:
            packets = [
                beacon_packet(9410, port, port + 1),
                metadata_packet(
                    9410,
                    "big_action_node",
                    version=6,
                    actions=[(action_name, action_id, action_schema, "demo.Big")],
                ),
            ]
            with FakeDiscovery(packets):
                out = run_cli(
                    [
                        "action",
                        "call",
                        action_name,
                        "demo.Big",
                        json.dumps({"data": big}),
                        "--timeout-ms",
                        "4000",
                    ],
                    cwd=self.ws,
                )
        finally:
            stop.set()
            sock.close()
            thread.join(timeout=2)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(seen["goal"], big)
        self.assertTrue(seen["feedback"] and seen["result"])
        self.assertGreaterEqual(len(seen["acks"]), 2)
        self.assertIn("status: Succeeded", out.stdout)
        self.assertIn("feedback:", out.stdout)
        self.assertIn("z" * 1000, out.stdout)

    def test_action_call_peer_skips_discovery(self):
        act_dir = self.ws / "demo" / "actions"
        act_dir.mkdir(parents=True)
        (act_dir / "Count.action").write_text("int64 count\n---\nint64 value\n---\nint64 progress\n")
        action_id = fnv1a64("count") & 0xFFFFFFFF
        action_schema = fnv1a64(
            "demo.Count{goal:count:i64;result:value:i64;feedback:progress:i64;}"
        )
        feedback_schema = fnv1a64("demo.CountFeedback{progress:i64;}")
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        sock.bind(("0.0.0.0", 0))
        port = sock.getsockname()[1]
        sock.settimeout(0.05)
        stop = threading.Event()
        seen = {"goal": None}

        def run_server():
            while not stop.is_set():
                try:
                    data, addr = sock.recvfrom(65535)
                except socket.timeout:
                    continue
                except OSError:
                    break
                parsed = decode_service_frame_packet(data)
                if parsed is None:
                    continue
                sender, topic_id, schema_id, seq, payload = parsed
                if not payload or payload[0] != 1:
                    continue
                goal_value, _ = read_varint(payload, 1)
                seen["goal"] = zigzag_decode(goal_value)
                sock.sendto(
                    service_frame_packet(
                        9420,
                        topic_id,
                        feedback_schema,
                        seq,
                        b"\x03" + push_varint(zigzag_encode(1)),
                    ),
                    addr,
                )
                sock.sendto(
                    service_frame_packet(
                        9420,
                        topic_id,
                        action_schema,
                        seq,
                        b"\x04\x01" + push_varint(zigzag_encode(7)),
                    ),
                    addr,
                )

        thread = threading.Thread(target=run_server, daemon=True)
        thread.start()
        try:
            out = run_cli(
                [
                    "action",
                    "call",
                    "count",
                    "demo.Count",
                    '{"count": 7}',
                    "--peer",
                    f"127.0.0.1:{port}",
                    "--timeout-ms",
                    "1500",
                ],
                cwd=self.ws,
            )
        finally:
            stop.set()
            sock.close()
            thread.join(timeout=2)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(seen["goal"], 7)
        self.assertIn("status: Succeeded", out.stdout)
        self.assertIn("value: 7", out.stdout)
        self.assertIn("progress: 1", out.stdout)
        bad = run_cli(
            ["action", "call", "count", "demo.Count", "{}", "--peer", "nope"],
            cwd=self.ws,
        )
        self.assertEqual(bad.returncode, 2)

    def test_param_set_calls_node_parameter_service(self):
        runtime = self.ws / "runtime"
        runtime.mkdir()
        service_name = "flesh/set_parameter"
        service_id = fnv1a64(service_name) & 0xFFFFFFFF
        schema_id = fnv1a64(
            "flesh.SetParameter{request:name:str;value:str;response:ok:bool;value:str;error:str;}"
        )
        param_names = ["rate_hz", "label"]
        calls = []

        def pack_str(value: str) -> bytes:
            raw = value.encode("utf-8")
            return push_varint(len(raw)) + raw

        def decode_param_request(req: bytes):
            nlen, pos = read_varint(req, 0)
            name = req[pos:pos + nlen].decode("utf-8")
            vlen, pos = read_varint(req, pos + nlen)
            value = req[pos:pos + vlen].decode("utf-8")
            return name, value

        def param_handler(req: bytes):
            name, value = decode_param_request(req)
            calls.append((name, value))
            if name not in param_names:
                return b"\x00" + pack_str("") + pack_str("unknown parameter")
            if name == "rate_hz":
                try:
                    canonical = str(int(value))
                except ValueError:
                    return b"\x00" + pack_str("") + pack_str("invalid value")
            else:
                canonical = value
            return b"\x01" + pack_str(canonical) + pack_str("")

        with FakeServiceResponder(801, param_handler) as responder:
            packets = [
                beacon_packet(801, responder.port, 18130),
                metadata_packet(
                    801,
                    "pnode",
                    version=3,
                    params=[
                        ("rate_hz", 2, "10"),
                        ("label", 5, "arm"),
                    ],
                    services=[(service_name, service_id, schema_id, "flesh.SetParameter")],
                ),
            ]
            with FakeDiscovery(packets):
                ok = run_cli(
                    ["param", "set", "pnode", "rate_hz", "25", "--timeout-ms", "1000"],
                    cwd=self.ws,
                    env={"XDG_RUNTIME_DIR": str(runtime)},
                )
                self.assertEqual(ok.returncode, 0, ok.stderr)
                self.assertIn("rate_hz = 25", ok.stdout)
                self.assertIn(("rate_hz", "25"), calls)

                by_id = run_cli(
                    ["param", "set", "801", "rate_hz", "-7", "--timeout-ms", "1000"],
                    cwd=self.ws,
                    env={"XDG_RUNTIME_DIR": str(runtime)},
                )
                self.assertEqual(by_id.returncode, 0, by_id.stderr)
                self.assertIn("rate_hz = -7", by_id.stdout)
                self.assertIn(("rate_hz", "-7"), calls)

                text_value = run_cli(
                    ["param", "set", "pnode", "label", "rover", "--timeout-ms", "1000"],
                    cwd=self.ws,
                    env={"XDG_RUNTIME_DIR": str(runtime)},
                )
                self.assertEqual(text_value.returncode, 0, text_value.stderr)
                self.assertIn("label = rover", text_value.stdout)

                bad_value = run_cli(
                    ["param", "set", "pnode", "rate_hz", "abc", "--timeout-ms", "1000"],
                    cwd=self.ws,
                    env={"XDG_RUNTIME_DIR": str(runtime)},
                )
                self.assertEqual(bad_value.returncode, 1)
                self.assertIn("invalid value", bad_value.stderr)

                missing = run_cli(
                    ["param", "set", "pnode", "missing", "1", "--timeout-ms", "1000"],
                    cwd=self.ws,
                    env={"XDG_RUNTIME_DIR": str(runtime)},
                )
                self.assertEqual(missing.returncode, 1)
                self.assertIn("unknown parameter", missing.stderr)

                usage = run_cli(["param", "set", "pnode", "rate_hz"], cwd=self.ws)
                self.assertEqual(usage.returncode, 2)

        no_node = run_cli(
            ["param", "set", "ghost", "rate_hz", "5", "--timeout-ms", "150"],
            cwd=self.ws,
            env={"XDG_RUNTIME_DIR": str(runtime)},
        )
        self.assertEqual(no_node.returncode, 1)
        self.assertIn("node not active or unknown", no_node.stderr)

        with FakeDiscovery(
            [
                beacon_packet(802, 18132, 18133),
                metadata_packet(802, "old_node", version=3, params=[("rate_hz", 2, "10")]),
            ]
        ):
            no_service = run_cli(
                ["param", "set", "old_node", "rate_hz", "5", "--timeout-ms", "500"],
                cwd=self.ws,
                env={"XDG_RUNTIME_DIR": str(runtime)},
            )
            self.assertEqual(no_service.returncode, 1)
            self.assertIn("no live parameter service", no_service.stderr)

        with FakeServiceResponder(803, lambda req: None) as responder:
            packets = [
                beacon_packet(803, responder.port, 18134),
                metadata_packet(
                    803,
                    "slow_node",
                    version=3,
                    services=[(service_name, service_id, schema_id, "flesh.SetParameter")],
                ),
            ]
            with FakeDiscovery(packets):
                timed_out = run_cli(
                    ["param", "set", "slow_node", "rate_hz", "5", "--timeout-ms", "200"],
                    cwd=self.ws,
                    env={"XDG_RUNTIME_DIR": str(runtime)},
                )
                self.assertEqual(timed_out.returncode, 1)
                self.assertIn("timed out", timed_out.stderr)

    def test_param_watch_prints_initial_value_and_changes(self):
        runtime = self.ws / "runtime"
        runtime.mkdir()
        first = [
            beacon_packet(9191, 17911, 17912),
            metadata_packet(9191, "watch_node", [("rate_hz", 2, "10")]),
        ]
        second = [
            beacon_packet(9191, 17911, 17912),
            metadata_packet(9191, "watch_node", [("rate_hz", 2, "25")]),
        ]
        env = {"XDG_RUNTIME_DIR": str(runtime)}
        with FakeDiscovery(first), FakeParamEvents(9191, [("rate_hz", "25", 11)]):
            out = run_cli(
                ["param", "watch", "watch_node", "rate_hz", "--count", "1", "--timeout-ms", "3000"],
                cwd=self.ws,
                env=env,
            )
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.splitlines(), ["10", "25"])


        with FakeDiscovery(first):
            timed = run_cli(
                ["param", "watch", "watch_node", "rate_hz", "--count", "1", "--timeout-ms", "700"],
                cwd=self.ws,
                env=env,
            )
        self.assertEqual(timed.returncode, 1)
        self.assertEqual(timed.stdout.splitlines(), ["10"])
        self.assertIn("timed out", timed.stderr)

    def test_topic_pub_defaults_to_continuous_publishing(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        self.addCleanup(sock.close)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.settimeout(1.5)
        env = self.shell_env()
        limited = run_cli(
            [
                "topic", "pub", "chatter", "demo.Ping",
                '{"seq": 1, "data": "hi"}',
                "--peer", f"127.0.0.1:{port}", "--rate", "100", "--count", "3",
            ],
            cwd=self.ws,
            env=env,
        )
        self.assertEqual(limited.returncode, 0, limited.stderr)
        self.assertIn("pub chatter seq=1", limited.stdout)
        self.assertIn("pub chatter seq=3", limited.stdout)
        self.assertIn("peers=1", limited.stdout)
        received = 0
        try:
            while True:
                data, _ = sock.recvfrom(4096)
                if data.startswith(b"FLSH"):
                    received += 1
        except socket.timeout:
            pass
        self.assertEqual(received, 3)

        quiet = run_cli(
            [
                "topic", "pub", "chatter", "demo.Ping",
                '{"seq": 1, "data": "hi"}',
                "--peer", f"127.0.0.1:{port}", "--rate", "100", "--count", "2", "--quiet",
            ],
            cwd=self.ws,
            env=env,
        )
        self.assertEqual(quiet.returncode, 0, quiet.stderr)
        self.assertNotIn("pub chatter", quiet.stdout)
        self.assertIn("OK published 2", quiet.stdout)
        quiet_received = 0
        try:
            while True:
                data, _ = sock.recvfrom(4096)
                if data.startswith(b"FLSH"):
                    quiet_received += 1
        except socket.timeout:
            pass
        self.assertEqual(quiet_received, 2)

        flags = run_cli(["__complete", "topic", "pub", "--"], cwd=self.ws, env=env)
        self.assertEqual(flags.returncode, 0, flags.stderr)
        self.assertIn("--quiet", flags.stdout.splitlines())

        proc = subprocess.Popen(
            [
                FLESH, "topic", "pub", "chatter", "demo.Ping",
                '{"seq": 1, "data": "hi"}',
                "--peer", f"127.0.0.1:{port}", "--rate", "50",
            ],
            cwd=self.ws,
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            got = 0
            deadline = time.monotonic() + 1.5
            while got < 3 and time.monotonic() < deadline:
                try:
                    data, _ = sock.recvfrom(4096)
                except socket.timeout:
                    continue
                if data.startswith(b"FLSH"):
                    got += 1
            self.assertGreaterEqual(got, 3)
            self.assertIsNone(proc.poll())
        finally:
            proc.terminate()
            try:
                proc.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()

    def test_qualified_message_service_json_and_completion(self):
        runtime = self.ws / "runtime"
        runtime.mkdir()
        for pkg in ("std_msgs", "geometry_msgs"):
            (self.ws / pkg / "messages").mkdir(parents=True)
            (self.ws / pkg / "package.blood").write_text(
                f'Package {{\n    name: "{pkg}"\n    src: "."\n}}\n'
            )
        (self.ws / "std_msgs" / "messages" / "Header.msg").write_text(
            "u64 stamp_ns\nstring frame_id\n"
        )
        (self.ws / "geometry_msgs" / "messages" / "Vector3.msg").write_text(
            "f64 x\nf64 y\nf64 z\n"
        )
        demo = self.ws / "demo"
        (demo / "messages" / "Imu.msg").write_text(
            "std_msgs.Header header\ngeometry_msgs.Vector3 acceleration\n"
        )
        services = demo / "services"
        services.mkdir()
        (services / "ReadImu.srv").write_text(
            "std_msgs.Header header\ngeometry_msgs.Vector3 acceleration\n"
            "---\nstd_msgs.Header copy\n"
        )
        service_schema = fnv1a64(
            "demo.ReadImu{request:header:std_msgs.Header;"
            "acceleration:geometry_msgs.Vector3;"
            "response:copy:std_msgs.Header;}"
        )

        def handler(req: bytes):
            stamp, pos = read_varint(req, 0)
            frame_len, pos = read_varint(req, pos)
            frame = req[pos : pos + frame_len]
            self.assertEqual((stamp, frame), (7, b"camera"))
            return push_varint(42) + push_varint(3) + b"imu"

        service_id = fnv1a64("read_imu") & 0xFFFFFFFF
        with FakeServiceResponder(611, handler) as responder:
            packets = [
                beacon_packet(611, responder.port, 18120),
                metadata_packet(
                    611,
                    "imu_server",
                    version=3,
                    services=[("read_imu", service_id, service_schema, "demo.ReadImu")],
                ),
            ]
            with FakeDiscovery(packets):
                out = run_cli(
                    [
                        "service", "call", "read_imu", "demo.ReadImu",
                        '{"header": {"stamp_ns": 7, "frame_id": "camera"}, '
                        '"acceleration": {"x": 1.0, "y": 2.0, "z": 3.0}}',
                        "--timeout-ms", "1000",
                    ],
                    cwd=self.ws,
                    env={"XDG_RUNTIME_DIR": str(runtime)},
                )
                self.assertEqual(out.returncode, 0, out.stderr)
                self.assertIn(
                    'copy: { stamp_ns: 42, frame_id: "imu" }', out.stdout
                )
                self.assertGreaterEqual(len(responder.calls), 1)

        env = {"XDG_RUNTIME_DIR": str(runtime)}
        tmpl = run_cli(
            ["__complete", "topic", "pub", "chatter", "demo.Imu", ""],
            cwd=self.ws, env=env,
        )
        self.assertEqual(tmpl.returncode, 0, tmpl.stderr)
        self.assertIn(
            '{"header": {"stamp_ns": 0, "frame_id": ""}, '
            '"acceleration": {"x": 0, "y": 0, "z": 0}}',
            tmpl.stdout,
        )
        nested = run_cli(
            ["__complete", "topic", "pub", "chatter", "demo.Imu", '{"header": {"'],
            cwd=self.ws, env=env,
        )
        self.assertEqual(nested.returncode, 0, nested.stderr)
        self.assertEqual(nested.stdout.splitlines(), ["stamp_ns", "frame_id"])

    def test_qualified_json_completion_uses_nested_package_for_bare_types(self):
        runtime = self.ws / "runtime"
        runtime.mkdir()
        other = self.ws / "zz_other"
        (other / "messages").mkdir(parents=True)
        (other / "package.blood").write_text(
            'Package {\n    name: "zz_other"\n    src: "."\n}\n'
        )
        (other / "messages" / "Foo.msg").write_text("u64 right\n")
        (other / "messages" / "Mid.msg").write_text("Foo foo\n")
        demo = self.ws / "demo"
        (demo / "messages" / "Foo.msg").write_text("u64 wrong\n")
        (demo / "messages" / "Wrapper.msg").write_text("zz_other.Mid mid\n")
        env = {"XDG_RUNTIME_DIR": str(runtime)}
        tmpl = run_cli(
            ["__complete", "topic", "pub", "chatter", "demo.Wrapper", ""],
            cwd=self.ws, env=env,
        )
        self.assertEqual(tmpl.returncode, 0, tmpl.stderr)
        self.assertIn('{"mid": {"foo": {"right": 0}}}', tmpl.stdout)

        nested = run_cli(
            [
                "__complete", "topic", "pub", "chatter", "demo.Wrapper",
                '{"mid": {"foo": {"',
            ],
            cwd=self.ws, env=env,
        )
        self.assertEqual(nested.returncode, 0, nested.stderr)
        self.assertEqual(nested.stdout.splitlines(), ["right"])

    def test_json_completion_for_topic_messages_and_service_requests(self):
        demo = self.ws / "demo"
        talker_src = demo / "src" / "talker.blood"
        talker_src.write_text(
            talker_src.read_text()
            + '\nfn bindings() {\n'
            + '    let node = flesh.Node.open("talker")\n'
            + '    let pub = node.advertise<demo.Ping>("json_static_topic", flesh.Lane.Critical)\n'
            + '}\n'
        )
        (demo / "messages" / "Inner.msg").write_text("u64 x\nbool flag\n")
        (demo / "messages" / "Rich.msg").write_text(
            "u64 seq\n"
            "bool enabled\n"
            "Inner inner\n"
            "Inner[] items\n"
            "str label\n"
        )
        services = demo / "services"
        services.mkdir()
        (services / "AddTwoInts.srv").write_text("int64 a\nint64 b\n---\nint64 sum\n")
        (services / "Outer.srv").write_text("Inner inner\nbool ready\n---\nint64 ok\n")

        def complete(args, shell=False):
            env = {"XDG_RUNTIME_DIR": str(self.ws / "runtime")}
            if shell:
                env["FLESH_COMPLETE_SHELL"] = "1"
            out = run_cli(["__complete", *args], cwd=self.ws, env=env)
            self.assertEqual(out.returncode, 0, (args, out.stderr))
            return out.stdout.splitlines()

        # Top-level message fields and prefix filtering, including TAB right
        # after the message/type before any JSON has been typed.
        self.assertEqual(
            complete(["topic", "pub", "chatter", "Rich", ""]),
            ['{"seq": 0, "enabled": false, "inner": {"x": 0, "flag": false}, "items": [], "label": ""}'],
        )
        self.assertEqual(
            complete(["topic", "pub", "chatter", "Rich", '{"']),
            ["seq", "enabled", "inner", "items", "label"],
        )
        self.assertEqual(complete(["topic", "pub", "chatter", "Rich", '{"se']), ["seq"])
        self.assertEqual(
            complete(["topic", "pub", "chatter", "Rich", '{"seq": 1, "']),
            ["enabled", "inner", "items", "label"],
        )
        self.assertEqual(
            complete(["topic", "pub", "chatter", "Rich", '{"seq": 1, "en']),
            ["enabled"],
        )

        # Nested message objects and arrays of message objects.
        self.assertEqual(
            complete(["topic", "pub", "chatter", "Rich", '{"inner": {"']),
            ["x", "flag"],
        )
        self.assertEqual(
            complete(["topic", "pub", "chatter", "Rich", '{"inner": {"fl']),
            ["flag"],
        )
        self.assertEqual(
            complete(["topic", "pub", "chatter", "Rich", '{"items": [{"']),
            ["x", "flag"],
        )
        self.assertEqual(
            complete(["topic", "pub", "chatter", "Rich", '{"items": [{"x": 1}, {"']),
            ["x", "flag"],
        )
        self.assertEqual(
            complete(["topic", "pub", "chatter", "Rich", '{"items": [{"x": 1, "']),
            ["flag"],
        )

        # Boolean value completion and partial literal filtering.
        self.assertEqual(
            complete(["topic", "pub", "chatter", "Rich", '{"enabled": ']),
            ["true", "false"],
        )
        self.assertEqual(
            complete(["topic", "pub", "chatter", "Rich", '{"enabled": tr']),
            ["true"],
        )
        self.assertEqual(
            complete(["topic", "pub", "chatter", "Rich", '{"label": "']),
            [],
        )
        self.assertEqual(
            complete(["topic", "pub", "chatter", "Rich", '{"seq": 1']),
            [],
        )

        # Empty value slots offer a placeholder for every scalar/shape, and
        # container starts let the next TAB complete inside them.
        self.assertEqual(
            complete(["topic", "pub", "chatter", "Rich", '{"seq": ']),
            ["0"],
        )
        self.assertEqual(
            complete(["topic", "pub", "chatter", "Rich", '{"label": ']),
            ['""'],
        )
        self.assertEqual(
            complete(["topic", "pub", "chatter", "Rich", '{"inner": ']),
            ["{"],
        )
        self.assertEqual(
            complete(["topic", "pub", "chatter", "Rich", '{"inner": {']),
            ["x", "flag"],
        )
        self.assertEqual(
            complete(["topic", "pub", "chatter", "Rich", '{"items": ']),
            ["["],
        )
        self.assertEqual(
            complete(["topic", "pub", "chatter", "Rich", '{"items": [']),
            ["{"],
        )
        self.assertEqual(
            complete(["topic", "pub", "chatter", "Rich", '{"items": [{"x": 1}, ']),
            ["{"],
        )
        self.assertEqual(
            complete(["topic", "pub", "chatter", "Rich", '{"items": [{"']),
            ["x", "flag"],
        )

        # Service request fields (including nested message fields and an
        # empty current word right after the service type).
        self.assertEqual(
            complete(["service", "call", "add_two_ints", "demo.AddTwoInts", ""]),
            ['{"a": 0, "b": 0}'],
        )
        self.assertEqual(
            complete(["service", "call", "add_two_ints", "demo.AddTwoInts", '{"']),
            ["a", "b"],
        )
        self.assertEqual(
            complete(["service", "call", "add_two_ints", "demo.AddTwoInts", '{"a": 2, "']),
            ["b"],
        )
        self.assertEqual(
            complete(["service", "call", "add_two_ints", "demo.Outer", '{"inner": {"']),
            ["x", "flag"],
        )
        self.assertEqual(
            complete(["service", "call", "add_two_ints", "demo.Outer", '{"ready": ']),
            ["true", "false"],
        )

        # Shell mode returns full replacement tokens and preserves opening quotes.
        self.assertEqual(
            complete(["topic", "pub", "chatter", "Rich", ""], shell=True),
            ["'{\"seq\": 0, \"enabled\": false, \"inner\": {\"x\": 0, \"flag\": false}, \"items\": [], \"label\": \"\"}'"],
        )
        self.assertEqual(
            complete(["service", "call", "add_two_ints", "demo.AddTwoInts", ""], shell=True),
            ["'{\"a\": 0, \"b\": 0}'"],
        )
        self.assertEqual(
            complete(["topic", "pub", "chatter", "Rich", "'{\"se"], shell=True),
            ["'{\"seq\":"],
        )
        self.assertEqual(
            complete(["topic", "pub", "chatter", "Rich", "'{\"seq\": 1, \""], shell=True),
            [
                "'{\"seq\": 1, \"enabled\":",
                "'{\"seq\": 1, \"inner\":",
                "'{\"seq\": 1, \"items\":",
                "'{\"seq\": 1, \"label\":",
            ],
        )
        self.assertEqual(
            complete(["service", "call", "add_two_ints", "demo.AddTwoInts", "'{\"a\": 2, \""], shell=True),
            ["'{\"a\": 2, \"b\":"],
        )
        self.assertEqual(
            complete(["topic", "pub", "chatter", "Rich", "'{\"seq\": "], shell=True),
            ["'{\"seq\": 0"],
        )
        self.assertEqual(
            complete(["topic", "pub", "chatter", "Rich", "'{\"items\": ["], shell=True),
            ["'{\"items\": [{"],
        )

        # Re-tabbing after a completed JSON argument must not insert another
        # template; it moves on to flags instead.
        self.assertEqual(
            complete(["service", "call", "add_two_ints", "demo.AddTwoInts", '{"a": 3, "b": 2}']),
            [],
        )
        after_service = complete(
            ["service", "call", "add_two_ints", "demo.AddTwoInts", '{"a": 3, "b": 2}', ""]
        )
        self.assertIn("--timeout-ms", after_service)
        self.assertNotIn('{"a": 0, "b": 0}', after_service)
        after_topic = complete(
            ["topic", "pub", "chatter", "Rich", '{"seq": 1, "enabled": true}', ""]
        )
        self.assertIn("--timeout-ms", after_service)
        self.assertIn("--lane", after_topic)
        self.assertFalse(any(line.startswith('{"seq": 0') for line in after_topic))

        # Existing positional completion still works.
        self.assertIn("demo.AddTwoInts", complete(["service", "call", "add_two_ints", ""]))
        static_types = complete(["topic", "pub", "json_static_topic", ""])
        self.assertIn("demo.Ping", static_types)
        self.assertNotIn("Rich", static_types)

    def test_action_list_info_call_and_completion(self):
        runtime = self.ws / "runtime"
        runtime.mkdir()
        demo = self.ws / "demo"
        actions = demo / "actions"
        actions.mkdir()
        (actions / "Countdown.action").write_text("u64 count\n---\nu64 final\n---\nu64 remaining\n")
        action_id = fnv1a64("countdown") & 0xFFFFFFFF
        action_schema = fnv1a64(
            "demo.Countdown{goal:count:u64;result:final:u64;feedback:remaining:u64;}"
        )
        feedback_schema = fnv1a64("demo.CountdownFeedback{remaining:u64;}")
        with FakeActionServer(
            501, action_schema, feedback_schema, feedbacks=(2, 1), final_value=3
        ) as server:
            packets = [
                beacon_packet(501, server.port, server.port + 1),
                metadata_packet(
                    501,
                    "action_server",
                    version=7,
                    actions=[("countdown", action_id, action_schema, "demo.Countdown")],
                    action_activity=[(action_id, action_schema, 4, 6, 2, 502)],
                    action_goals=[(action_id, action_schema, 9001, 502, 1, 123)],
                ),
                beacon_packet(502, 18411, 18412),
                metadata_packet(
                    502,
                    "action_client",
                    version=7,
                    action_clients=[("countdown", action_id, action_schema, "demo.Countdown")],
                    action_client_activity=[
                        (action_id, action_schema, 5, 4, 1, 1, 0, 250, 900)
                    ],
                ),
            ]
            with FakeDiscovery(packets):
                listed = run_cli(
                    ["action", "list", "--timeout-ms", "500"],
                    cwd=self.ws,
                    env={"XDG_RUNTIME_DIR": str(runtime)},
                )
                self.assertEqual(listed.returncode, 0, listed.stderr)
                self.assertIn("ACTION", listed.stdout)
                self.assertIn("CLIENTS", listed.stdout)
                self.assertIn("GOALS", listed.stdout)
                self.assertIn("FEEDBACKS", listed.stdout)
                self.assertIn("ACTIVE", listed.stdout)
                self.assertRegex(
                    listed.stdout,
                    r"countdown\s+demo\.Countdown\s+0x[0-9a-f]+\s+1\s+1\s+1\s+4\s+6\s+2",
                )

                info = run_cli(
                    ["action", "info", "countdown", "--timeout-ms", "500"],
                    cwd=self.ws,
                    env={"XDG_RUNTIME_DIR": str(runtime)},
                )
                self.assertEqual(info.returncode, 0, info.stderr)
                self.assertIn("goals=4", info.stdout)
                self.assertIn("feedbacks=6", info.stdout)
                self.assertIn("cancels=2", info.stdout)
                self.assertIn("last_client=action_client (id=502)", info.stdout)
                self.assertIn("Clients:", info.stdout)
                self.assertIn("action_client", info.stdout)
                self.assertIn("Active goals:", info.stdout)
                self.assertIn("goal=9001", info.stdout)
                self.assertIn("status=running", info.stdout)
                self.assertIn("age=123ms", info.stdout)
                self.assertIn("attempts=5", info.stdout)
                self.assertIn("last_us=250", info.stdout)
                self.assertIn("max_us=900", info.stdout)

                called = run_cli(
                    [
                        "action",
                        "call",
                        "countdown",
                        "demo.Countdown",
                        '{"count": 3}',
                        "--timeout-ms",
                        "2000",
                    ],
                    cwd=self.ws,
                    env={"XDG_RUNTIME_DIR": str(runtime)},
                )
                self.assertEqual(called.returncode, 0, called.stderr)
                self.assertIn("feedback:", called.stdout)
                self.assertIn("remaining: 2", called.stdout)
                self.assertIn("remaining: 1", called.stdout)
                self.assertIn("status: Succeeded", called.stdout)
                self.assertIn("final: 3", called.stdout)
                self.assertTrue(server.saw_goal)

                cancelled = run_cli(
                    [
                        "action",
                        "call",
                        "countdown",
                        "demo.Countdown",
                        '{"count": 3}',
                        "--timeout-ms",
                        "2000",
                        "--cancel-after-ms",
                        "120",
                    ],
                    cwd=self.ws,
                    env={"XDG_RUNTIME_DIR": str(runtime)},
                )
                # The normal fake server responds immediately with a result,
                # so this also proves a late cancel does not corrupt a result.
                self.assertEqual(cancelled.returncode, 0, cancelled.stderr)
                self.assertIn("status: Succeeded", cancelled.stdout)

                cancel_out = run_cli(
                    ["action", "cancel", "countdown", "9001", "--timeout-ms", "500"],
                    cwd=self.ws,
                    env={"XDG_RUNTIME_DIR": str(runtime)},
                )
                self.assertEqual(cancel_out.returncode, 0, cancel_out.stderr)
                self.assertIn("cancel requested", cancel_out.stdout)
                deadline = time.monotonic() + 1.0
                while not server.saw_admin_cancel and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertIn(9001, server.saw_admin_cancel)

                missing_goal = run_cli(
                    ["action", "cancel", "countdown", "9999", "--timeout-ms", "500"],
                    cwd=self.ws,
                    env={"XDG_RUNTIME_DIR": str(runtime)},
                )
                self.assertEqual(missing_goal.returncode, 1)
                self.assertIn("active goal", missing_goal.stderr)

                top = run_cli(
                    ["__complete", "action", ""],
                    cwd=self.ws,
                    env={"XDG_RUNTIME_DIR": str(runtime)},
                )
                self.assertEqual(top.returncode, 0, top.stderr)
                for sub in ("list", "info", "call", "cancel", "help"):
                    self.assertIn(sub, top.stdout.splitlines())
                active = run_cli(
                    ["__complete", "action", "info", ""],
                    cwd=self.ws,
                    env={"XDG_RUNTIME_DIR": str(runtime)},
                )
                self.assertEqual(active.returncode, 0, active.stderr)
                self.assertIn("countdown", active.stdout.splitlines())
                local = run_cli(
                    ["__complete", "action", "call", "countdown", ""],
                    cwd=self.ws,
                    env={"XDG_RUNTIME_DIR": str(runtime)},
                )
                self.assertEqual(local.returncode, 0, local.stderr)
                self.assertIn("demo.Countdown", local.stdout.splitlines())
                goal = run_cli(
                    ["__complete", "action", "call", "countdown", "demo.Countdown", ""],
                    cwd=self.ws,
                    env={"XDG_RUNTIME_DIR": str(runtime)},
                )
                self.assertEqual(goal.returncode, 0, goal.stderr)
                self.assertIn('{"count": 0}', goal.stdout.splitlines())

        with FakeActionServer(
            502, action_schema, feedback_schema, wait_cancel=True
        ) as server:
            packets = [
                beacon_packet(502, server.port, server.port + 1),
                metadata_packet(
                    502,
                    "cancel_server",
                    version=5,
                    actions=[("countdown", action_id, action_schema, "demo.Countdown")],
                ),
            ]
            with FakeDiscovery(packets):
                cancelled = run_cli(
                    [
                        "action",
                        "call",
                        "countdown",
                        "demo.Countdown",
                        '{"count": 3}',
                        "--timeout-ms",
                        "2000",
                        "--cancel-after-ms",
                        "120",
                    ],
                    cwd=self.ws,
                    env={"XDG_RUNTIME_DIR": str(runtime)},
                )
                self.assertEqual(cancelled.returncode, 0, cancelled.stderr)
                self.assertIn("status: Canceled", cancelled.stdout)
                self.assertIn("final: 0", cancelled.stdout)
                self.assertTrue(server.saw_cancel)

    def test_node_info_shows_services_and_actions_with_clients(self):
        runtime = self.ws / "runtime"
        runtime.mkdir()
        service_id = fnv1a64("add_two_ints") & 0xFFFFFFFF
        action_id = fnv1a64("fibonacci") & 0xFFFFFFFF
        packets = [
            beacon_packet(701, 18501, 18502),
            metadata_packet(
                701,
                "combo_node",
                version=6,
                services=[("add_two_ints", service_id, 0x1111, "demo.AddTwoInts")],
                clients=[("add_two_ints", service_id, 0x1111, "demo.AddTwoInts")],
                actions=[("fibonacci", action_id, 0x2222, "demo.Fibonacci")],
                action_clients=[("fibonacci", action_id, 0x2222, "demo.Fibonacci")],
            ),
        ]
        with FakeDiscovery(packets):
            info = run_cli(
                ["node", "info", "combo_node", "--timeout-ms", "500"],
                cwd=self.ws,
                env={"XDG_RUNTIME_DIR": str(runtime)},
            )
            self.assertEqual(info.returncode, 0, info.stderr)
            for heading in (
                "Service servers:",
                "Service clients:",
                "Action servers:",
                "Action clients:",
            ):
                self.assertIn(heading, info.stdout)
            self.assertIn("add_two_ints (demo.AddTwoInts)", info.stdout)
            self.assertIn("fibonacci (demo.Fibonacci)", info.stdout)

    def test_metadata_v5_shows_service_client_counters_and_latency(self):
        runtime = self.ws / "runtime"
        runtime.mkdir()
        service_id = fnv1a64("add_two_ints") & 0xFFFFFFFF
        schema = 0x3333
        packets = [
            beacon_packet(601, 18401, 18402),
            metadata_packet(
                601,
                "server_v5",
                version=5,
                services=[("add_two_ints", service_id, schema, "demo.AddTwoInts")],
                activity=[(service_id, schema, 5, 2, 602, 150, 900)],
            ),
            beacon_packet(602, 18403, 18404),
            metadata_packet(
                602,
                "client_v5",
                version=5,
                clients=[("add_two_ints", service_id, schema, "demo.AddTwoInts")],
                client_activity=[(service_id, schema, 4, 2, 2, 1, 1)],
            ),
        ]
        with FakeDiscovery(packets):
            info = run_cli(
                ["service", "info", "add_two_ints", "--timeout-ms", "500"],
                cwd=self.ws,
                env={"XDG_RUNTIME_DIR": str(runtime)},
            )
            self.assertEqual(info.returncode, 0, info.stderr)
            self.assertIn("calls=5", info.stdout)
            self.assertIn("retries=2", info.stdout)
            self.assertIn("last_us=150", info.stdout)
            self.assertIn("max_us=900", info.stdout)
            self.assertIn("calls=4", info.stdout)
            self.assertIn("ok=2", info.stdout)
            self.assertIn("errors=2", info.stdout)
            self.assertIn("timeouts=1", info.stdout)
            self.assertIn("inflight=1", info.stdout)

    def test_topic_echo_and_hz_explain_tensor_topics(self):
        demo_src = self.ws / "demo" / "src" / "talker.blood"
        demo_src.write_text(
            demo_src.read_text()
            + '\nfn bindings() {\n'
            + '    let node = flesh.Node.open("talker")\n'
            + '    let cam = node.advertise_tensor("camera")\n'
            + '}\n'
        )
        hz = run_cli(["topic", "hz", "camera", "--timeout-ms", "50"], cwd=self.ws)
        self.assertEqual(hz.returncode, 1, hz.stderr)
        self.assertIn("bulk tensor topic", hz.stderr)
        self.assertIn("topic echo", hz.stderr)
        # Tensor echo auto-detects bulk topics and waits for a tensor frame.
        echo = run_cli(["topic", "echo", "camera", "--timeout-ms", "50"], cwd=self.ws)
        self.assertEqual(echo.returncode, 1, echo.stderr)
        self.assertIn("timeout waiting for tensor topic", echo.stderr)

    def test_tensor_publish_and_echo_round_trip(self):
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("0.0.0.0", 0))
        listener.listen(1)
        listener.settimeout(3.0)
        port = listener.getsockname()[1]
        got = {}

        def accept_one():
            try:
                conn, _ = listener.accept()
                conn.settimeout(2.0)
                data = b""
                while len(data) < 52:
                    chunk = conn.recv(52 - len(data))
                    if not chunk:
                        break
                    data += chunk
                if len(data) == 52:
                    plen = struct.unpack_from("<I", data, 44)[0]
                    while len(data) < 52 + plen:
                        chunk = conn.recv(52 + plen - len(data))
                        if not chunk:
                            break
                        data += chunk
                got["frame"] = data
                conn.close()
            except OSError as exc:
                got["error"] = str(exc)
            finally:
                listener.close()

        thread = threading.Thread(target=accept_one, daemon=True)
        thread.start()
        with FakeDiscovery([beacon_packet(555, 18001, port)]):
            pub = run_cli(
                [
                    "topic",
                    "pub",
                    "camera",
                    "Tensor",
                    '{"dtype":"f32","shape":[2,2],"data":[1,2,3,4]}',
                    "--count",
                    "1",
                    "--rate",
                    "100",
                ],
                cwd=self.ws,
            )
        thread.join(timeout=3)
        self.assertEqual(pub.returncode, 0, pub.stderr)
        self.assertIn("published 1 tensor", pub.stdout)
        frame = got.get("frame", b"")
        self.assertEqual(len(frame), 52 + 4 + 2 + 16 + 16, got)
        self.assertEqual(frame[5], 2)
        self.assertEqual(frame[6], 3)
        plen = struct.unpack_from("<I", frame, 44)[0]
        self.assertEqual(plen, 4 + 18 + 16)
        values = struct.unpack_from("<ffff", frame, 52 + 4 + 18)
        self.assertEqual(values, (1.0, 2.0, 3.0, 4.0))

        bad = run_cli(
            [
                "topic",
                "pub",
                "camera",
                "Tensor",
                '{"dtype":"f32","shape":[2,2],"data":[1,2]}',
                "--count",
                "1",
            ],
            cwd=self.ws,
        )
        self.assertEqual(bad.returncode, 1)
        self.assertIn("elements", bad.stderr)

        with FakeTensorPublisher("camera", [2, 2], [1.5, 2.5, 3.5, 4.5]):
            echo = run_cli(
                ["topic", "echo", "camera", "--tensor", "--count", "1", "--timeout-ms", "3000"],
                cwd=self.ws,
            )
        self.assertEqual(echo.returncode, 0, echo.stderr)
        self.assertIn("tensor: camera", echo.stdout)
        self.assertIn("dtype: f32", echo.stdout)
        self.assertIn("shape: [2, 2]", echo.stdout)
        self.assertIn("numel: 4", echo.stdout)
        self.assertIn("data: [1.5, 2.5, 3.5, 4.5]", echo.stdout)

    def test_topic_info_completion_avoids_metadata_fallback_duplicates(self):
        runtime = self.ws / "runtime"
        runtime.mkdir()
        topic_name = "remote_topic"
        schema_id = 0x1234
        with FakeTopicNode(7777, "remote_node", topic_name, schema_id):
            listed = run_cli(
                ["topic", "list", "--timeout-ms", "800"],
                cwd=self.ws,
                env={"XDG_RUNTIME_DIR": str(runtime)},
            )
            self.assertEqual(listed.returncode, 0, listed.stderr)
            self.assertIn(topic_name, listed.stdout)
            comp = run_cli(
                ["__complete", "topic", "info", ""],
                cwd=self.ws,
                env={"XDG_RUNTIME_DIR": str(runtime)},
            )
            self.assertEqual(comp.returncode, 0, comp.stderr)
            names = comp.stdout.splitlines()
            self.assertIn(topic_name, names)
            fallback = f"topic_{fnv1a64(topic_name) & 0xFFFFFFFF:08x}"
            self.assertNotIn(fallback, names)
            self.assertEqual(len(names), len(set(names)))

    def test_topic_completion_uses_only_active_topics(self):
        runtime = self.ws / "runtime"
        runtime.mkdir()
        demo_src = self.ws / "demo" / "src" / "talker.blood"
        demo_src.write_text(
            demo_src.read_text()
            + '\nfn bindings() {\n'
            + '    let node = flesh.Node.open("talker")\n'
            + '    let pub = node.advertise<demo.Ping>("inactive_static", flesh.Lane.Critical)\n'
            + '}\n'
        )
        (self.ws / "demo" / "messages" / "Other.msg").write_text("u64 x\n")
        ping_schema = fnv1a64("demo.Ping{seq:u64;data:str;}")
        cmd_id = fnv1a64("cmd") & 0xFFFFFFFF
        extra_id = fnv1a64("extra") & 0xFFFFFFFF
        packets = [
            beacon_packet(7777, 18140, 18141),
            metadata_packet(
                7777,
                "active_node",
                version=3,
                topics=[
                    ("cmd", cmd_id, 2, ping_schema, True, False),
                    ("extra", extra_id, 2, 0x2222, False, True),
                ],
            ),
        ]
        with FakeDiscovery(packets):
            for sub in ("pub", "echo", "hz"):
                out = run_cli(
                    ["__complete", "topic", sub, ""],
                    cwd=self.ws,
                    env={"XDG_RUNTIME_DIR": str(runtime)},
                )
                self.assertEqual(out.returncode, 0, out.stderr)
                names = out.stdout.splitlines()
                self.assertIn("cmd", names, (sub, names))
                self.assertIn("extra", names, (sub, names))
                self.assertNotIn("inactive_static", names)
                self.assertNotIn("add_two_ints", names)
            msg_out = run_cli(
                ["__complete", "topic", "pub", "cmd", ""],
                cwd=self.ws,
                env={"XDG_RUNTIME_DIR": str(runtime)},
            )
            self.assertEqual(msg_out.returncode, 0, msg_out.stderr)
            msg_names = msg_out.stdout.splitlines()
            self.assertIn("demo.Ping", msg_names)
            self.assertIn("Ping", msg_names)
            self.assertNotIn("demo.Other", msg_names)
            self.assertNotIn("Other", msg_names)

    def test_launch_completion_keeps_current_workspace_with_active_underlay(self):
        self.runtime = self.ws / "runtime"
        under = self.ws / "under"
        under.mkdir()
        (under / "workspace.blood").write_text('Workspace { members: ["other"] }\n')
        make_package(under, "other")
        q = shlex.quote
        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(under))} >/dev/null
            echo ==exec==
            {q(FLESH)} __complete launch ""
            echo ==list==
            {q(FLESH)} __complete launch list ""
        """
        out = self.run_shell(script, cwd=self.ws)
        self.assertEqual(out.returncode, 0, out.stderr)
        exec_out = out.stdout.split("==exec==", 1)[1].split("==", 1)[0].splitlines()
        list_out = out.stdout.split("==list==", 1)[1].splitlines()
        self.assertIn("demo", exec_out)
        self.assertIn("other", exec_out)
        self.assertIn("demo", list_out)
        self.assertIn("other", list_out)

    def test_build_generates_qualified_message_types(self):
        demo = self.ws / "demo"
        (demo / "messages" / "Inner.msg").write_text("u64 x\n")
        (demo / "messages" / "Qualified.msg").write_text(
            "std_msgs.Header header\n"
            "std_msgs/Header header_slash\n"
            "std_msgs.Header[] headers\n"
            "geometry_msgs.Pose[] poses\n"
            "Inner inner\n"
        )
        bin_dir, log = install_fake_blood(self.ws)
        out = run_cli(
            ["build"],
            cwd=self.ws,
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
            },
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        generated = (demo / "build" / "generated" / "qualified.blood").read_text()
        self.assertIn("pub header: std_msgs.Header,", generated)
        self.assertIn("pub header_slash: std_msgs.Header,", generated)
        self.assertIn("pub headers: Vec<std_msgs.Header>,", generated)
        self.assertIn("pub poses: Vec<geometry_msgs.Pose>,", generated)
        self.assertIn("pub inner: Inner,", generated)
        canonical = (
            "demo.Qualified{header:std_msgs.Header;header_slash:std_msgs.Header;"
            "headers:Vec<std_msgs.Header>;poses:Vec<geometry_msgs.Pose>;inner:Inner;}"
        )
        schema = f"0x{fnv1a64(canonical):016x}"
        self.assertIn(f"{schema}u64", generated)
        listed = run_cli(["message", "list", str(self.ws)])
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertIn(schema, listed.stdout)

        (demo / "messages" / "Bad.msg").write_text("std_msgs..Header bad\n")
        bad = run_cli(
            ["build"],
            cwd=self.ws,
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
            },
        )
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("unknown field type", bad.stderr.lower())

    def test_build_escapes_reserved_message_names(self):
        demo = self.ws / "demo"
        (demo / "messages" / "String.msg").write_text("string data\n")
        (demo / "messages" / "HasString.msg").write_text(
            "String value\nstd_msgs.String other\n"
        )
        bin_dir, log = install_fake_blood(self.ws)
        out = run_cli(
            ["build"],
            cwd=self.ws,
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
            },
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        generated = demo / "build" / "generated"
        string_code = (generated / "string.blood").read_text()
        self.assertIn("pub struct r#String {", string_code)
        self.assertIn("impl flesh.Message for r#String {", string_code)
        self.assertIn(f"0x{fnv1a64('demo.String{data:str;}'):016x}u64", string_code)
        has_code = (generated / "has_string.blood").read_text()
        self.assertIn("pub value: r#String,", has_code)
        self.assertIn("pub other: std_msgs.r#String,", has_code)
        canonical = "demo.HasString{value:String;other:std_msgs.String;}"
        self.assertIn(f"0x{fnv1a64(canonical):016x}u64", has_code)

    def test_build_generates_empty_message(self):
        demo = self.ws / "demo"
        (demo / "messages" / "Empty.msg").write_text("# an empty message\n")
        (demo / "messages" / "Blank.msg").write_text("")
        bin_dir, log = install_fake_blood(self.ws)
        out = run_cli(
            ["build"],
            cwd=self.ws,
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
            },
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        generated = demo / "build" / "generated"
        for name, msg in (("empty", "Empty"), ("blank", "Blank")):
            code = (generated / f"{name}.blood").read_text()
            self.assertIn(f"pub struct {msg} {{", code)
            self.assertIn(f"impl flesh.Message for {msg}", code)
            self.assertIn(f"0x{fnv1a64(f'demo.{msg}{{}}'):016x}u64", code)

    def test_build_generates_service_types(self):
        demo = self.ws / "demo"
        services = demo / "services"
        services.mkdir()
        (services / "AddTwoInts.srv").write_text(
            "# add two integers\n"
            "int64 a\n"
            "int64 b\n"
            "---\n"
            "int64 sum\n"
        )
        (services / "EmptyBoth.srv").write_text("---\n")
        (services / "EmptyResp.srv").write_text("u64 id\n---\n")
        bin_dir, log = install_fake_blood(self.ws)
        out = run_cli(
            ["build"],
            cwd=self.ws,
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
            },
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        generated = demo / "build" / "generated"
        self.assertTrue((generated / "ping.blood").exists())
        add = (generated / "add_two_ints.blood").read_text()
        self.assertIn("pub struct AddTwoIntsRequest", add)
        self.assertIn("pub struct AddTwoIntsResponse", add)
        self.assertIn("pub a: i64", add)
        self.assertIn("pub b: i64", add)
        self.assertIn("pub sum: i64", add)
        self.assertIn("impl flesh.Message for AddTwoIntsRequest", add)
        self.assertIn("impl flesh.Message for AddTwoIntsResponse", add)
        self.assertIn("impl flesh.Service for AddTwoIntsRequest", add)
        self.assertIn('fn service_type_name() -> str', add)
        self.assertIn('"demo.AddTwoInts"', add)
        self.assertRegex(add, r"0x[0-9a-f]{16}u64")
        action_dir = demo / "actions"
        action_dir.mkdir()
        (action_dir / "Countdown.action").write_text("u64 count\n---\nu64 final\n---\nu64 remaining\n")
        out2 = run_cli(
            ["build"],
            cwd=self.ws,
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
            },
        )
        self.assertEqual(out2.returncode, 0, out2.stderr)
        action_code = (generated / "countdown.blood").read_text()
        self.assertIn("pub struct CountdownGoal", action_code)
        self.assertIn("pub struct CountdownResult", action_code)
        self.assertIn("pub struct CountdownFeedback", action_code)
        self.assertIn("impl flesh.Message for CountdownGoal", action_code)
        self.assertIn("impl flesh.Action for CountdownGoal", action_code)
        self.assertIn('"demo.Countdown"', action_code)

        empty = (generated / "empty_both.blood").read_text()
        self.assertIn("pub struct EmptyBothRequest", empty)
        self.assertIn("pub struct EmptyBothResponse", empty)
        self.assertIn("impl flesh.Service for EmptyBothRequest", empty)
        resp_empty = (generated / "empty_resp.blood").read_text()
        self.assertIn("pub id: u64", resp_empty)

    def test_service_definition_errors_are_reported(self):
        demo = self.ws / "demo"
        services = demo / "services"
        services.mkdir()
        bin_dir, log = install_fake_blood(self.ws)
        cases = [
            ("missing", "Missing.srv", "u64 a\n", "separator"),
            ("double", "Double.srv", "u64 a\n---\nu64 b\n---\n", "separator"),
            ("duplicate", "Dup.srv", "u64 a\nu64 a\n---\n", "duplicate"),
            ("badfield", "Bad.srv", "a b c\n---\n", "expected"),
            ("lower", "lower.srv", "u64 a\n---\n", "Capitalized"),
            ("collision", "PingRequest.srv", "u64 a\n---\n", ""),
        ]
        # Add a message whose generated name collides with Ping.srv request.
        (demo / "messages" / "PingRequest.msg").write_text("u64 x\n")
        for label, name, content, needle in cases:
            if label == "collision":
                (services / "Ping.srv").write_text("u64 a\n---\n")
                name = "Ping.srv"
                needle = "collides"
            else:
                for f in services.glob("*.srv"):
                    f.unlink()
                (services / name).write_text(content)
            out = run_cli(
                ["build"],
                cwd=self.ws,
                env={
                    "PATH": f"{bin_dir}:{os.environ['PATH']}",
                    "FAKE_BLOOD_LOG": str(log),
                },
            )
            self.assertNotEqual(out.returncode, 0, (label, out.stdout, out.stderr))
            self.assertIn(name, out.stderr)
            if needle:
                self.assertIn(needle.lower(), out.stderr.lower(), (label, out.stderr))

    def test_build_stages_active_workspace_underlay(self):
        self.runtime = self.ws / "runtime"
        target = self.ws / "target"
        target.mkdir()
        (target / "workspace.blood").write_text('Workspace { members: ["app"] }\n')
        make_package(target, "app", deps=["core"], messages=True)
        under = self.ws / "core_ws"
        under.mkdir()
        (under / "workspace.blood").write_text('Workspace { members: ["."] }\n')
        (under / "package.blood").write_text(
            'Package {\n    name: "core"\n    src: "src"\n}\n'
        )
        (under / "src").mkdir()
        (under / "src" / "lib.blood").write_text(
            "namespace core\n\npub fn value() -> u64 {\n    1u64\n}\n"
        )
        bin_dir, log = install_fake_blood(self.ws)
        q = shlex.quote
        script = f"""
            set -eu
            cd {q(str(target))}
            {q(FLESH)} workspace add {q(str(under))} >/dev/null
            {q(FLESH)} build
        """
        out = self.run_shell(
            script,
            cwd=target,
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
            },
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        calls = read_blood_log(log)
        self.assertEqual(len(calls), 1, calls)
        call = calls[0]
        cwd = Path(call["cwd"])
        self.assertEqual(cwd.name, "app")
        self.assertNotEqual(cwd, (target / "app").resolve())
        stage_root = Path(call["workspace_root"])
        self.assertEqual(stage_root, cwd.parent)
        self.assertFalse(stage_root.exists())
        self.assertIn('"app"', call["workspace"])
        self.assertIn('"_underlay/0"', call["workspace"])
        self.assertNotIn("vendor", call["workspace"])
        self.assertIn("package.blood", call["files"])
        self.assertIn("src/main.blood", call["files"])
        self.assertIn("build/generated/ping.blood", call["files"])
        self.assertIn("_underlay/0/package.blood", call["tree"])
        self.assertIn("_underlay/0/src/lib.blood", call["tree"])
        self.assertNotIn("_underlay/0/workspace.blood", call["tree"])
        args = call["args"]
        self.assertEqual(args[:2], ["build", "app.main"])
        out_arg = args[args.index("-o") + 1]
        expected_out = str((target / "app" / "build" / "app").resolve())
        self.assertEqual(out_arg, expected_out)
        self.assertTrue((target / "app" / "build" / "generated" / "ping.blood").exists())
        self.assertTrue((target / "app" / "build" / "app").exists())

    def test_build_does_not_stage_without_needed_underlay(self):
        self.runtime = self.ws / "runtime"
        target = self.ws / "target"
        target.mkdir()
        (target / "workspace.blood").write_text('Workspace { members: ["app"] }\n')
        make_package(target, "app")
        unrelated = self.ws / "unrelated"
        unrelated.mkdir()
        (unrelated / "workspace.blood").write_text(
            'Workspace { members: ["other"] }\n'
        )
        make_package(unrelated, "other")
        bin_dir, log = install_fake_blood(self.ws)
        q = shlex.quote
        script = f"""
            set -eu
            cd {q(str(target))}
            {q(FLESH)} build
            {q(FLESH)} workspace add {q(str(unrelated))} >/dev/null
            {q(FLESH)} build
        """
        out = self.run_shell(
            script,
            cwd=target,
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
            },
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        calls = read_blood_log(log)
        self.assertEqual(len(calls), 2, calls)
        for call in calls:
            self.assertEqual(Path(call["cwd"]), (target / "app").resolve())
            self.assertEqual(
                call["args"], ["build", "app.main", "-o", "build/app"]
            )
            self.assertEqual(Path(call["workspace_root"]), target.resolve())

    def test_build_uses_underlay_priority_and_transitive_closure(self):
        self.runtime = self.ws / "runtime"
        target = self.ws / "target"
        target.mkdir()
        (target / "workspace.blood").write_text('Workspace { members: ["app"] }\n')
        make_package(target, "app", deps=["core"])
        low = self.ws / "low"
        low.mkdir()
        (low / "workspace.blood").write_text('Workspace { members: ["core"] }\n')
        make_package(low, "core", marker="LOW")
        high = self.ws / "high"
        high.mkdir()
        (high / "workspace.blood").write_text(
            'Workspace { members: ["core", "util", "extra"] }\n'
        )
        make_package(high, "core", deps=["util"], marker="HIGH")
        make_package(high, "util", marker="UTIL")
        make_package(high, "extra", marker="EXTRA")
        bin_dir, log = install_fake_blood(self.ws)
        q = shlex.quote
        script = f"""
            set -eu
            cd {q(str(target))}
            {q(FLESH)} workspace add {q(str(low))} >/dev/null
            {q(FLESH)} workspace add {q(str(high))} >/dev/null
            {q(FLESH)} build
        """
        out = self.run_shell(
            script,
            cwd=target,
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
            },
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        calls = read_blood_log(log)
        self.assertEqual(len(calls), 1)
        call = calls[0]
        markers = call["markers"]
        self.assertEqual(markers.get("_underlay/0/core/marker.txt"), "HIGH")
        self.assertEqual(markers.get("_underlay/0/util/marker.txt"), "UTIL")
        self.assertNotIn("LOW", markers.values())
        self.assertNotIn("EXTRA", markers.values())
        self.assertIn("_underlay/0/core/package.blood", call["tree"])
        self.assertIn("_underlay/0/util/package.blood", call["tree"])
        self.assertFalse(
            any(p.startswith("_underlay/0/extra") for p in call["tree"])
        )

    def test_underlay_symlink_rejection_and_cleanup(self):
        self.runtime = self.ws / "runtime"
        target = self.ws / "target"
        target.mkdir()
        (target / "workspace.blood").write_text('Workspace { members: ["app"] }\n')
        make_package(target, "app", deps=["core"])
        under = self.ws / "under"
        under.mkdir()
        (under / "workspace.blood").write_text('Workspace { members: ["core"] }\n')
        pkg = make_package(under, "core")
        os.symlink("main.blood", pkg / "src" / "link.blood")
        bin_dir, log = install_fake_blood(self.ws)
        q = shlex.quote
        before = set(Path("/tmp").glob(".flesh-workspace.blood-tmp-*"))
        script = f"""
            set -eu
            cd {q(str(target))}
            {q(FLESH)} workspace add {q(str(under))} >/dev/null
            {q(FLESH)} build
        """
        out = self.run_shell(
            script,
            cwd=target,
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
            },
        )
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("symbolic link", out.stderr)
        self.assertFalse(log.exists())
        after = set(Path("/tmp").glob(".flesh-workspace.blood-tmp-*"))
        self.assertEqual(before, after)

    def test_test_deps_only_follow_selected_target_packages(self):
        self.runtime = self.ws / "runtime"
        target1 = self.ws / "target1"
        target1.mkdir()
        (target1 / "workspace.blood").write_text(
            'Workspace { members: ["app"] }\n'
        )
        make_package(target1, "app", test_deps=["testlib"])
        target2 = self.ws / "target2"
        target2.mkdir()
        (target2 / "workspace.blood").write_text(
            'Workspace { members: ["app"] }\n'
        )
        make_package(target2, "app", deps=["core"])
        under = self.ws / "under"
        under.mkdir()
        (under / "workspace.blood").write_text(
            'Workspace { members: ["testlib", "core", "under_extra"] }\n'
        )
        make_package(under, "testlib", marker="TESTLIB")
        make_package(under, "core", test_deps=["under_extra"], marker="CORE")
        make_package(under, "under_extra", marker="UNDER_EXTRA")
        bin_dir, log = install_fake_blood(self.ws)
        q = shlex.quote
        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(under))} >/dev/null
            cd {q(str(target1))}
            {q(FLESH)} build
            {q(FLESH)} check
            cd {q(str(target2))}
            {q(FLESH)} build
        """
        out = self.run_shell(
            script,
            cwd=target1,
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
            },
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        calls = read_blood_log(log)
        self.assertEqual(len(calls), 3, calls)
        self.assertEqual(Path(calls[0]["cwd"]), (target1 / "app").resolve())
        check_call = calls[1]
        self.assertEqual(
            Path(check_call["cwd"]), Path(check_call["workspace_root"])
        )
        self.assertNotEqual(
            Path(check_call["workspace_root"]), target1.resolve()
        )
        self.assertIn("_underlay/0/testlib/package.blood", check_call["tree"])
        self.assertIn('"_underlay/0/testlib"', check_call["workspace"])
        self.assertNotEqual(
            Path(calls[2]["workspace_root"]), (target2 / "app").resolve()
        )
        self.assertIn("_underlay/0/core/package.blood", calls[2]["tree"])
        self.assertIn('"_underlay/0/core"', calls[2]["workspace"])
        self.assertNotIn(
            "_underlay/0/under_extra/package.blood", calls[2]["tree"]
        )
        self.assertNotIn("_underlay/0/testlib/package.blood", calls[2]["tree"])

    def test_check_and_test_target_only_in_staged_workspace(self):
        self.runtime = self.ws / "runtime"
        target = self.ws / "target"
        target.mkdir()
        (target / "workspace.blood").write_text(
            'Workspace { members: ["app", "unrelated"] }\n'
        )
        make_package(target, "app", deps=["core"])
        make_package(target, "unrelated")
        under = self.ws / "under"
        under.mkdir()
        (under / "workspace.blood").write_text(
            'Workspace { members: ["core", "extra"] }\n'
        )
        make_package(under, "core", test_deps=["extra"], marker="CORE")
        make_package(under, "extra", marker="EXTRA")
        bin_dir, log = install_fake_blood(self.ws)
        q = shlex.quote
        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(under))} >/dev/null
            cd {q(str(target))}
            {q(FLESH)} check
            {q(FLESH)} test -k smoke
            {q(FLESH)} check app
            {q(FLESH)} workspace clear >/dev/null
            {q(FLESH)} check app
        """
        out = self.run_shell(
            script,
            cwd=target,
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
            },
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        calls = read_blood_log(log)
        self.assertEqual(len(calls), 4, calls)
        check_call = calls[0]
        self.assertEqual(
            Path(check_call["cwd"]), Path(check_call["workspace_root"])
        )
        self.assertEqual(check_call["args"][0], "check")
        self.assertEqual(set(check_call["args"][1:]), {"app", "unrelated"})
        self.assertIn('"_underlay/0/core"', check_call["workspace"])
        self.assertNotIn("extra", check_call["workspace"].replace("_underlay/0/core", ""))
        self.assertNotIn("_underlay/0/extra", check_call["tree"])
        test_call = calls[1]
        self.assertEqual(
            Path(test_call["cwd"]), Path(test_call["workspace_root"])
        )
        self.assertEqual(test_call["args"][:3], ["test", "-k", "smoke"])
        self.assertEqual(set(test_call["args"][3:]), {"app", "unrelated"})
        staged_app_call = calls[2]
        self.assertEqual(
            Path(staged_app_call["cwd"]),
            Path(staged_app_call["workspace_root"]) / "app",
        )
        self.assertEqual(staged_app_call["args"], ["check"])
        self.assertIn('"_underlay/0/core"', staged_app_call["workspace"])
        self.assertNotIn("unrelated", staged_app_call["workspace"])
        direct_call = calls[3]
        self.assertEqual(Path(direct_call["cwd"]), (target / "app").resolve())
        self.assertEqual(Path(direct_call["workspace_root"]), target.resolve())
        self.assertEqual(direct_call["args"], ["check"])

    def test_missing_dependency_and_cycle_do_not_break_closure(self):
        self.runtime = self.ws / "runtime"
        target1 = self.ws / "target1"
        target1.mkdir()
        (target1 / "workspace.blood").write_text(
            'Workspace { members: ["app"] }\n'
        )
        make_package(target1, "app", deps=["missing"])
        target2 = self.ws / "target2"
        target2.mkdir()
        (target2 / "workspace.blood").write_text(
            'Workspace { members: ["app"] }\n'
        )
        make_package(target2, "app", deps=["core"])
        under = self.ws / "under"
        under.mkdir()
        (under / "workspace.blood").write_text(
            'Workspace { members: ["other", "core", "util"] }\n'
        )
        make_package(under, "other")
        make_package(under, "core", deps=["util"])
        make_package(under, "util", deps=["core"])
        bin_dir, log = install_fake_blood(self.ws)
        q = shlex.quote
        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(under))} >/dev/null
            cd {q(str(target1))}
            {q(FLESH)} build
            cd {q(str(target2))}
            {q(FLESH)} build
        """
        out = self.run_shell(
            script,
            cwd=target1,
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
            },
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        calls = read_blood_log(log)
        self.assertEqual(len(calls), 2, calls)
        self.assertEqual(Path(calls[0]["cwd"]), (target1 / "app").resolve())
        self.assertEqual(Path(calls[0]["workspace_root"]), target1.resolve())
        self.assertIn("build", calls[0]["args"])
        second = calls[1]
        self.assertEqual(
            Path(second["workspace_root"]), Path(second["cwd"]).parent
        )
        self.assertIn("_underlay/0/core/package.blood", second["tree"])
        self.assertIn("_underlay/0/util/package.blood", second["tree"])

    def test_run_uses_staged_workspace_and_original_cwd(self):
        self.runtime = self.ws / "runtime"
        target = self.ws / "target"
        target.mkdir()
        (target / "workspace.blood").write_text('Workspace { members: ["app"] }\n')
        make_package(target, "app", deps=["core"], node="worker")
        under = self.ws / "under"
        under.mkdir()
        (under / "workspace.blood").write_text('Workspace { members: ["core"] }\n')
        make_package(under, "core")
        bin_dir, log = install_fake_blood(self.ws)
        run_log = self.ws / "run.log"
        q = shlex.quote
        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(under))} >/dev/null
            cd {q(str(target))}
            {q(FLESH)} run app worker -- hello world
        """
        out = self.run_shell(
            script,
            cwd=target,
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
                "FAKE_RUN_LOG": str(run_log),
                "FAKE_BLOOD_EXECUTABLE": "1",
            },
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        calls = read_blood_log(log)
        self.assertEqual(len(calls), 1, calls)
        call = calls[0]
        self.assertEqual(call["args"][0], "build")
        self.assertEqual(call["args"][1], "app.worker.main")
        cwd = Path(call["cwd"])
        stage_root = Path(call["workspace_root"])
        self.assertEqual(cwd, stage_root / "app")
        self.assertNotEqual(cwd, (target / "app").resolve())
        self.assertFalse(stage_root.exists())
        runs = read_blood_log(run_log)
        self.assertEqual(len(runs), 1, runs)
        self.assertEqual(Path(runs[0]["cwd"]), target.resolve())
        self.assertEqual(runs[0]["argv"], ["hello", "world"])

    def test_run_param_merges_into_flesh_params(self):
        self.runtime = self.ws / "runtime"
        target = self.ws / "target"
        target.mkdir()
        (target / "workspace.blood").write_text('Workspace { members: ["app"] }\n')
        make_package(target, "app", deps=["core"], node="worker")
        under = self.ws / "under"
        under.mkdir()
        (under / "workspace.blood").write_text('Workspace { members: ["core"] }\n')
        make_package(under, "core")
        bin_dir, log = install_fake_blood(self.ws)
        run_log = self.ws / "run.log"
        q = shlex.quote
        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(under))} >/dev/null
            cd {q(str(target))}
            {q(FLESH)} run --param rate_hz=10 --param label=new --param {q('strnum="42"')} --param flag=true --param raw=hello app worker -- arg1
        """
        out = self.run_shell(
            script,
            cwd=target,
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
                "FAKE_RUN_LOG": str(run_log),
                "FAKE_BLOOD_EXECUTABLE": "1",
                "FLESH_PARAMS": '{"inherited":1,"rate_hz":5,"label":"old"}',
            },
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        runs = read_blood_log(run_log)
        self.assertEqual(len(runs), 1, runs)
        self.assertEqual(runs[0]["argv"], ["arg1"])
        params = json.loads(runs[0]["env"]["FLESH_PARAMS"])
        self.assertEqual(
            params,
            {
                "inherited": 1,
                "rate_hz": 10,
                "label": "new",
                "strnum": "42",
                "flag": True,
                "raw": "hello",
            },
        )

        # Without --param, inherited FLESH_PARAMS is passed through unchanged.
        run_log.unlink()
        shell_no_param = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(under))} >/dev/null
            cd {q(str(target))}
            {q(FLESH)} run app worker
        """
        out2 = self.run_shell(
            shell_no_param,
            cwd=target,
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
                "FAKE_RUN_LOG": str(run_log),
                "FAKE_BLOOD_EXECUTABLE": "1",
                "FLESH_PARAMS": '{"inherited":1}',
            },
        )
        self.assertEqual(out2.returncode, 0, out2.stderr)
        runs2 = read_blood_log(run_log)
        self.assertEqual(runs2[0]["env"]["FLESH_PARAMS"], '{"inherited":1}')

        # --param is also accepted after the package/node; args after "--"
        # are passed through literally, including literal --param tokens.
        run_log.unlink()
        shell_trailing = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(under))} >/dev/null
            cd {q(str(target))}
            {q(FLESH)} run app worker --childarg --param tail=9 -- --param literal
        """
        out3 = self.run_shell(
            shell_trailing,
            cwd=target,
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
                "FAKE_RUN_LOG": str(run_log),
                "FAKE_BLOOD_EXECUTABLE": "1",
                "FLESH_PARAMS": '{"inherited":1}',
            },
        )
        self.assertEqual(out3.returncode, 0, out3.stderr)
        runs3 = read_blood_log(run_log)
        self.assertEqual(runs3[0]["argv"], ["--childarg", "--param", "literal"])
        self.assertEqual(
            json.loads(runs3[0]["env"]["FLESH_PARAMS"]),
            {"inherited": 1, "tail": 9},
        )

    def test_run_param_rejects_bad_input_before_running(self):
        self.runtime = self.ws / "runtime"
        target = self.ws / "target"
        target.mkdir()
        (target / "workspace.blood").write_text('Workspace { members: ["app"] }\n')
        make_package(target, "app", deps=["core"], node="worker")
        under = self.ws / "under"
        under.mkdir()
        (under / "workspace.blood").write_text('Workspace { members: ["core"] }\n')
        make_package(under, "core")
        bin_dir, log = install_fake_blood(self.ws)
        run_log = self.ws / "run.log"
        q = shlex.quote
        base_env = {
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "FAKE_BLOOD_LOG": str(log),
            "FAKE_RUN_LOG": str(run_log),
            "FAKE_BLOOD_EXECUTABLE": "1",
        }
        shell = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(under))} >/dev/null
            cd {q(str(target))}
            if {q(FLESH)} run --param missing-equals app worker >/dev/null 2>err1.txt; then exit 11; fi
            if FLESH_PARAMS='{{bad' {q(FLESH)} run --param x=1 app worker >/dev/null 2>err2.txt; then exit 12; fi
            if FLESH_PARAMS='{{"x":null}}' {q(FLESH)} run --param y=1 app worker >/dev/null 2>err3.txt; then exit 13; fi
            true
        """
        out = self.run_shell(shell, cwd=target, env=base_env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertFalse(run_log.exists())
        self.assertIn("--param", (target / "err1.txt").read_text())
        self.assertIn("FLESH_PARAMS", (target / "err2.txt").read_text())
        self.assertIn("null", (target / "err3.txt").read_text())

    def test_run_without_underlay_keeps_blood_run(self):
        self.runtime = self.ws / "runtime"
        target = self.ws / "target"
        target.mkdir()
        (target / "workspace.blood").write_text('Workspace { members: ["app"] }\n')
        make_package(target, "app", node="worker")
        unrelated = self.ws / "unrelated"
        unrelated.mkdir()
        (unrelated / "workspace.blood").write_text(
            'Workspace { members: ["other"] }\n'
        )
        make_package(unrelated, "other")
        bin_dir, log = install_fake_blood(self.ws)
        q = shlex.quote
        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(unrelated))} >/dev/null
            cd {q(str(target))}
            {q(FLESH)} run app worker -- hello
        """
        out = self.run_shell(
            script,
            cwd=target,
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
            },
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        calls = read_blood_log(log)
        self.assertEqual(len(calls), 1, calls)
        self.assertEqual(Path(calls[0]["cwd"]), target.resolve())
        self.assertEqual(
            calls[0]["args"], ["run", "app.worker.main", "--", "hello"]
        )

    def test_stale_or_empty_active_workspace_does_not_block_build(self):
        self.runtime = self.ws / "runtime"
        target = self.ws / "target"
        target.mkdir()
        (target / "workspace.blood").write_text('Workspace { members: ["app"] }\n')
        make_package(target, "app")
        target_dep = self.ws / "target_dep"
        target_dep.mkdir()
        (target_dep / "workspace.blood").write_text(
            'Workspace { members: ["app", "lib"] }\n'
        )
        make_package(target_dep, "app", deps=["lib"])
        make_package(target_dep, "lib")
        stale = self.ws / "stale"
        stale.mkdir()
        (stale / "workspace.blood").write_text('Workspace { members: ["gone"] }\n')
        make_package(stale, "gone")
        empty = self.ws / "empty"
        empty.mkdir()
        (empty / "workspace.blood").write_text('Workspace { members: ["none"] }\n')
        bin_dir, log = install_fake_blood(self.ws)
        q = shlex.quote
        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(stale))} >/dev/null
            rm -rf {q(str(stale))}
            cd {q(str(target))}
            {q(FLESH)} build
            cd {q(str(target_dep))}
            {q(FLESH)} build app
            {q(FLESH)} workspace clear >/dev/null
            {q(FLESH)} workspace add {q(str(empty))} >/dev/null
            cd {q(str(target))}
            {q(FLESH)} build
        """
        out = self.run_shell(
            script,
            cwd=target,
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
            },
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        calls = read_blood_log(log)
        self.assertEqual(len(calls), 3, calls)
        self.assertEqual(Path(calls[0]["cwd"]), (target / "app").resolve())
        self.assertEqual(Path(calls[1]["cwd"]), (target_dep / "app").resolve())
        self.assertEqual(Path(calls[1]["workspace_root"]), target_dep.resolve())
        self.assertEqual(Path(calls[2]["cwd"]), (target / "app").resolve())

    def test_subdirectory_build_ignores_malformed_sibling_without_active_workspaces(self):
        self.runtime = self.ws / "runtime"
        target = self.ws / "target"
        target.mkdir()
        (target / "workspace.blood").write_text(
            'Workspace { members: ["app", "bad"] }\n'
        )
        make_package(target, "app")
        bad = target / "bad"
        bad.mkdir()
        (bad / "package.blood").write_text('Package {\n    src: "."\n}\n')
        bin_dir, log = install_fake_blood(self.ws)
        q = shlex.quote
        script = f"""
            set -eu
            cd {q(str(target))}
            {q(FLESH)} build app
        """
        out = self.run_shell(
            script,
            cwd=target,
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
            },
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        calls = read_blood_log(log)
        self.assertEqual(len(calls), 1, calls)
        self.assertEqual(Path(calls[0]["cwd"]), (target / "app").resolve())
        self.assertEqual(Path(calls[0]["workspace_root"]), target.resolve())

    def test_standalone_package_run_with_underlay(self):
        self.runtime = self.ws / "runtime"
        base = Path(tempfile.mkdtemp(prefix="flesh-standalone-"))
        self.addCleanup(shutil.rmtree, base, True)
        standalone = base / "standalone"
        standalone.mkdir()
        (standalone / "package.blood").write_text(
            'Package {\n    name: "app"\n    src: "."\n'
            '    deps: [Dep { name: "core" }]\n}\n'
        )
        (standalone / "src").mkdir()
        (standalone / "src" / "worker.blood").write_text(
            "namespace app.worker\n\npub fn main() -> i32 {\n    0\n}\n"
        )
        under = base / "under"
        under.mkdir()
        (under / "workspace.blood").write_text('Workspace { members: ["core"] }\n')
        make_package(under, "core")
        bin_dir, log = install_fake_blood(self.ws)
        run_log = self.ws / "run.log"
        q = shlex.quote
        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(under))} >/dev/null
            cd {q(str(standalone))}
            {q(FLESH)} run app worker -- hi
        """
        out = self.run_shell(
            script,
            cwd=standalone,
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
                "FAKE_RUN_LOG": str(run_log),
                "FAKE_BLOOD_EXECUTABLE": "1",
            },
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        calls = read_blood_log(log)
        self.assertEqual(len(calls), 1, calls)
        self.assertEqual(calls[0]["args"][0], "build")
        cwd = Path(calls[0]["cwd"])
        self.assertEqual(cwd.name, "app")
        self.assertNotEqual(cwd, standalone.resolve())
        runs = read_blood_log(run_log)
        self.assertEqual(Path(runs[0]["cwd"]), standalone.resolve())
        self.assertEqual(runs[0]["argv"], ["hi"])

    def test_target_root_package_manifest_preservation_and_lock(self):
        self.runtime = self.ws / "runtime"
        target = self.ws / "target_root"
        (target / "src").mkdir(parents=True)
        manifest = (
            'Workspace {\n'
            '    members: ["."]\n'
            '    toolchain: "0.0.28"\n'
            '    grants: [Grant { via: ["flesh"], source: .Blood, caps: [.Fs] }]\n'
            '}\n'
        )
        (target / "workspace.blood").write_text(manifest)
        (target / "package.blood").write_text(
            'Package {\n    name: "app"\n    src: "."\n'
            '    deps: [Dep { name: "core" }]\n}\n'
        )
        (target / "src" / "main.blood").write_text(
            "namespace app\n\npub fn main() -> i32 {\n    0\n}\n"
        )
        lock_text = "Lock {\n  deps: []\n}\n"
        (target / "package.lock").write_text(lock_text)
        under = self.ws / "under_root"
        under.mkdir()
        (under / "workspace.blood").write_text('Workspace { members: ["core"] }\n')
        make_package(under, "core")
        bin_dir, log = install_fake_blood(self.ws)
        q = shlex.quote
        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(under))} >/dev/null
            cd {q(str(target))}
            {q(FLESH)} build
        """
        out = self.run_shell(
            script,
            cwd=target,
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
            },
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        calls = read_blood_log(log)
        self.assertEqual(len(calls), 1, calls)
        call = calls[0]
        stage_root = Path(call["workspace_root"])
        self.assertEqual(Path(call["cwd"]), stage_root)
        self.assertIn('"."', call["workspace"])
        self.assertIn('"_underlay/0/core"', call["workspace"])
        self.assertIn('toolchain: "0.0.28"', call["workspace"])
        self.assertIn('Grant { via: ["flesh"]', call["workspace"])
        self.assertIn("package.blood", call["files"])
        self.assertIn("src/main.blood", call["files"])
        self.assertIn("workspace.blood", call["files"])
        self.assertIn("package.lock", call["files"])
        self.assertEqual(call["package_lock"], lock_text)
        args = call["args"]
        self.assertEqual(
            args[args.index("-o") + 1],
            str((target / "build" / "app").resolve()),
        )
        self.assertTrue((target / "build" / "app").exists())

    def test_target_workspace_shadows_underlay_package(self):
        self.runtime = self.ws / "runtime"
        target = self.ws / "target"
        target.mkdir()
        (target / "workspace.blood").write_text(
            'Workspace { members: ["app", "core"] }\n'
        )
        make_package(target, "app", deps=["core"])
        make_package(target, "core", marker="TARGET")
        under = self.ws / "under"
        under.mkdir()
        (under / "workspace.blood").write_text('Workspace { members: ["core"] }\n')
        make_package(under, "core", marker="UNDER")
        bin_dir, log = install_fake_blood(self.ws)
        q = shlex.quote
        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(under))} >/dev/null
            cd {q(str(target))}
            {q(FLESH)} build app
        """
        out = self.run_shell(
            script,
            cwd=target,
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
            },
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        calls = read_blood_log(log)
        self.assertEqual(len(calls), 1, calls)
        self.assertEqual(Path(calls[0]["cwd"]), (target / "app").resolve())
        self.assertEqual(Path(calls[0]["workspace_root"]), target.resolve())
        self.assertNotIn("_underlay", calls[0]["workspace"])
        self.assertEqual(
            calls[0]["markers"].get("core/marker.txt"), "TARGET"
        )

    def test_underlay_cross_package_message_generation_staging_only(self):
        self.runtime = self.ws / "runtime"
        target = self.ws / "target"
        target.mkdir()
        (target / "workspace.blood").write_text('Workspace { members: ["app"] }\n')
        app = make_package(target, "app", deps=["std_msgs"])
        (app / "messages").mkdir()
        (app / "messages" / "Imu.msg").write_text("std_msgs.Header header\n")
        under = self.ws / "under"
        under.mkdir()
        (under / "workspace.blood").write_text('Workspace { members: ["std_msgs"] }\n')
        msgs = make_package(under, "std_msgs")
        (msgs / "messages").mkdir()
        (msgs / "messages" / "Header.msg").write_text("u64 stamp_ns\nstring frame_id\n")
        bin_dir, log = install_fake_blood(self.ws)
        q = shlex.quote
        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(under))} >/dev/null
            cd {q(str(target))}
            {q(FLESH)} build
        """
        out = self.run_shell(
            script, cwd=target,
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
            },
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        generated = (app / "build" / "generated" / "imu.blood").read_text()
        self.assertIn("pub header: std_msgs.Header,", generated)
        calls = read_blood_log(log)
        self.assertEqual(len(calls), 1)
        self.assertIn("build/generated/imu.blood", calls[0]["files"])
        self.assertIn("_underlay/0/std_msgs/build/generated/header.blood", calls[0]["tree"])
        self.assertFalse((msgs / "build").exists())

    def test_build_library_package_in_staged_workspace_scopes_check(self):
        self.runtime = self.ws / "runtime"
        target = self.ws / "target"
        target.mkdir()
        (target / "workspace.blood").write_text('Workspace { members: ["lib"] }\n')
        lib = target / "lib"
        (lib / "src").mkdir(parents=True)
        (lib / "package.blood").write_text(
            'Package {\n    name: "lib"\n    src: "."\n'
            '    deps: [Dep { name: "core" }]\n}\n'
        )
        (lib / "src" / "lib.blood").write_text(
            "namespace lib\n\npub fn value() -> u64 {\n    1u64\n}\n"
        )
        under = self.ws / "under"
        under.mkdir()
        (under / "workspace.blood").write_text('Workspace { members: ["core"] }\n')
        make_package(under, "core")
        bin_dir, log = install_fake_blood(self.ws)
        q = shlex.quote
        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(under))} >/dev/null
            cd {q(str(target))}
            {q(FLESH)} build
        """
        out = self.run_shell(
            script,
            cwd=target,
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
            },
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        calls = read_blood_log(log)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["args"], ["check", "lib"])

    def test_underlay_messages_generated_in_staging_only(self):
        self.runtime = self.ws / "runtime"
        target = self.ws / "target"
        target.mkdir()
        (target / "workspace.blood").write_text('Workspace { members: ["app"] }\n')
        make_package(target, "app", deps=["core"])
        under = self.ws / "under"
        under.mkdir()
        (under / "workspace.blood").write_text('Workspace { members: ["core"] }\n')
        core = make_package(under, "core", messages=True)
        bin_dir, log = install_fake_blood(self.ws)
        q = shlex.quote
        script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(under))} >/dev/null
            cd {q(str(target))}
            {q(FLESH)} build
        """
        out = self.run_shell(
            script,
            cwd=target,
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
            },
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        calls = read_blood_log(log)
        self.assertEqual(len(calls), 1)
        self.assertIn(
            "_underlay/0/core/build/generated/ping.blood", calls[0]["tree"]
        )
        self.assertFalse((core / "build").exists())

    def test_staged_run_cleans_up_on_build_or_program_failure(self):
        self.runtime = self.ws / "runtime"
        target = self.ws / "target"
        target.mkdir()
        (target / "workspace.blood").write_text('Workspace { members: ["app"] }\n')
        make_package(target, "app", deps=["core"], node="worker")
        under = self.ws / "under"
        under.mkdir()
        (under / "workspace.blood").write_text('Workspace { members: ["core"] }\n')
        make_package(under, "core")
        bin_dir, log = install_fake_blood(self.ws)
        q = shlex.quote
        base_script = f"""
            set -eu
            {q(FLESH)} workspace add {q(str(under))} >/dev/null
            cd {q(str(target))}
            if {q(FLESH)} run app worker -- hi; then exit 99; fi
        """
        out = self.run_shell(
            base_script,
            cwd=target,
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
                "FAKE_BLOOD_FAIL_BUILD": "1",
            },
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        calls = read_blood_log(log)
        self.assertEqual(len(calls), 1)
        self.assertFalse(Path(calls[0]["workspace_root"]).exists())
        log.unlink()
        run_log = self.ws / "run.log"
        out = self.run_shell(
            base_script,
            cwd=target,
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "FAKE_BLOOD_LOG": str(log),
                "FAKE_RUN_LOG": str(run_log),
                "FAKE_BLOOD_EXECUTABLE": "1",
                "FAKE_RUN_FAIL": "1",
            },
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        calls = read_blood_log(log)
        self.assertEqual(len(calls), 1)
        self.assertFalse(Path(calls[0]["workspace_root"]).exists())
        self.assertEqual(len(read_blood_log(run_log)), 1)

    def test_unknown_command_and_usage_errors(self):
        bad = run_cli(["not-a-command"])
        self.assertEqual(bad.returncode, 2)
        self.assertIn("unknown command", bad.stderr)

        missing = run_cli(["topic", "info"])
        self.assertEqual(missing.returncode, 2)
        self.assertIn("usage: flesh topic info", missing.stderr)


if __name__ == "__main__":
    unittest.main()
