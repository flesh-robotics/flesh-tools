# `flesh` CLI reference

The `flesh` binary is the workspace CLI shipped by `flesh-tools`. It wraps
Blood builds/runs, compiles `.msg` messages and `.srv` services through
`msgc`, manages per-terminal workspace underlays, and provides live
node/topic/parameter/service inspection and calls.

Global exit status: `0` success, `1` build/runtime/lookup failure, `2` invalid
usage/options.

## Workspace commands

```sh
flesh workspace add <DIR>       # load a workspace for this terminal
flesh workspace list            # list this terminal's workspaces, priority order
flesh workspace remove <DIR>    # unload one workspace
flesh workspace clear           # unload all workspaces
```

Workspace state is keyed to the terminal session (or shell process in
non-TTY shells), so separate terminals, tmux panes, and SSH sessions have
independent lists. `add` accepts a workspace root or any directory beneath it
and stores the canonical root; adding an existing workspace moves it to highest
priority. Loaded workspaces act as underlays for `build`, `check`, `test`, and
`run`, and as lookup roots for inspection/completion when the current directory
is outside a target workspace. A workspace target always shadows an underlay
package with the same name.

## Build and run

```sh
flesh build [DIR] [blood build flags...]
flesh check [DIR] [blood check flags...]
flesh test  [DIR] [blood test flags...]
flesh run   [blood build flags...] [--param name=value...] <package> <node> [--param name=value...] [-- args...]
flesh list  [DIR]
```

- `build`/`check`/`test` discover packages recursively under `DIR` (default
  `.`), regenerate `.msg` messages and `.srv` services into each package's
  `build/generated/`, order packages by dependencies, and invoke Blood from
  the package directory. `.srv` files generate CamelCase
  `<Name>Request`/`<Name>Response` types with `flesh.Message` and
  `flesh.Service` impls; invalid or colliding definitions fail with
  `path:line:column: message` diagnostics.
- `run` resolves `<package> <node>` from active workspaces (or the current
  workspace when none are loaded), runs run-flag parsing, stages underlays when
  needed, and launches the entry with the remaining arguments.
- Build flags (`--dev`, `--release`, `--symbols`, `--offline`, `--target`)
  must appear before the node. `--param name=value` is repeatable and
  recognized before or after the package/node (before an explicit `--`
  separator); after the node, `--param` is the only `flesh run` flag accepted,
  and arguments after `--` are passed literally to the program, including
  literal `--param` tokens. Values
  split at the first `=` and are parsed as JSON booleans, numbers, or quoted
  strings when valid, otherwise as raw strings; `null` is rejected and
  repeated names use the last value. Overrides merge per key over inherited
  `FLESH_PARAMS`; without `--param`, inherited `FLESH_PARAMS` is passed through
  unchanged. Invalid JSON, non-object values, or `null` fail before starting
  the entry.
- `list` prints discovered packages and their paths.

Common build flags are forwarded to Blood, including `--dev`, `--release`,
`--offline`, `--symbols`, and `--target <triple>`.

## Launch files

```sh
flesh launch list [package]
flesh launch [blood build flags...] <package> <launch> [--arg name=value ...]
```

- `launch list` discovers `<package>/launch/*.yaml` in the current workspace
  first, then active workspaces in priority order; package collisions resolve
  like other workspace lookups. With no package, all visible packages are
  listed. Malformed YAML reports `path:line:column: message` and exits 1.
- `launch` accepts the launch name with or without `.yaml`. Build flags are
  the same as `build`/`run` (`--dev`, `--release`, `--symbols`, `--offline`,
  `--target <triple>`); they apply to every built entry.
- Launch YAML is a mapping with optional `description`, optional `arguments`
  default scalars, optional top-level `namespace` and `remappings`, and a
  non-empty `nodes` sequence or `includes`/`include` declarations. Each node
  needs `package` and `executable`; optional `name` (defaults to
  `executable`), `args` (sequence), `env` (mapping), `params` (mapping of
  non-null scalars), `namespace`, `remappings` (mapping or `from:=to`
  sequence), `respawn` (boolean) and `respawn_delay_ms` (or `respawn_delay`
  seconds, default 500 ms). Include entries accept `{ package?, file|launch,
  args?, namespace?, remappings? }` and load `<package>/launch/<file>.yaml`;
  includes may nest and cycles, missing files and duplicate fully-qualified
  node labels are errors. Namespaces compose as `/a/b`; remappings merge
  outer-to-inner with later rules winning. Supported YAML subset:
  indentation mappings/sequences, inline flow sequences (`[...]`), comments,
  quoted/plain scalars, booleans, numbers, and `null`; tabs, anchors/aliases,
  tags, block scalars, inline mappings and multi-document files are rejected
  with location errors.
- `--arg name=value` (repeatable, last wins) overrides declared `arguments`.
  `${name}` placeholders in scalar node fields substitute launch arguments;
  undeclared `--arg` names, duplicate argument declarations and unknown
  placeholders fail validation before building or spawning. An argument with
  a `null` default is required and must be supplied via `--arg`.
- Launch always builds all distinct node entries once in a temporary staged
  workspace (current workspace packages plus active-underlay dependencies and
  message generation), without modifying source workspaces, then removes the
  staging tree after shutdown.
- Children run with cwd equal to the launch-owner package's source root. Each
  child environment starts from the parent, overlays the node's `env`, and
  gets `FLESH_PARAMS` from a per-key merge: inherited `FLESH_PARAMS` → node
  `env.FLESH_PARAMS` → launch node `params`. Invalid JSON, non-object
  `FLESH_PARAMS`, or `null` values fail before any child starts.
- Launch sets `FLESH_NAMESPACE` and `FLESH_REMAPPINGS` for namespaced or
  remapped nodes (after node `env`, overriding those keys); core `Node.open`
  applies them to node identity, topics and services.
- Child stdout and stderr are merged and every line is prefixed with
  `[<label>] ` (namespace path plus node name when namespaced). A non-respawn
  child exit nonzero sends SIGTERM (then SIGKILL after a short grace period)
  to siblings and the launcher exits 1. A child exiting 0 does not stop
  siblings. `respawn: true` restarts an exited child after its delay (doubling
  per attempt up to `respawn_max_delay_ms`) without stopping siblings;
  `respawn_max` limits restarts and `respawn_max_delay_ms` caps backoff.
  `on_exit: ignore` ignores nonzero exits; `on_exit: shutdown` stops siblings
  on any exit while preserving the exit status. Stopping the launch kills
  current children and suppresses respawn. Ctrl-C/SIGTERM stops all children
  and returns 130/143.
- A node may declare at most 32 parameters, names are at most 64 bytes and
  canonical values at most 256 bytes, with at most 4096 bytes of encoded
  parameter section (and 8192 bytes total discovery metadata).

## Message commands

```sh
flesh message list [DIR]
flesh message show <Message> [DIR]
```

Lists or prints `.msg` definitions and their computed schema ids. With no
`DIR`, active workspaces are searched (or `.` when none are loaded).
`<Message>` may be `Package.Message` or an unambiguous bare message name.

## Live inspection

All live commands use UDP discovery (default port 7401) and return active
entities observed during the timeout window (default 1300 ms).

```sh
flesh node list [--timeout-ms N]
flesh node info <name|id> [--timeout-ms N]
flesh topic list [DIR] [--timeout-ms N]
flesh topic info <topic> [--timeout-ms N]
flesh param get <node-name|id> <param-name> [--timeout-ms N]
flesh param set <node-name|id> <param-name> <value> [--timeout-ms N]
flesh param watch <node-name|id> <param-name> [--count N] [--timeout-ms N]
flesh param list <node-name|id> [--timeout-ms N]
flesh param dump <node-name|id> [--timeout-ms N]
```

- `node list` and `node info` report the node name, robot id, host, UDP
  control/TCP bulk ports, freshness, published/subscribed topics, service
  servers/clients, and action servers/clients from the node's live discovery
  metadata. IDs may be decimal or `0x` hex.
- `param get` prints only the canonical parameter value; missing nodes or
  parameters exit 1. `param list` prints declared names and types, and `param
  dump` prints names, types and values in declaration order. If several active
  nodes share a target name the commands report ambiguity with node ids and
  suggest using an id. Parameters are announced in discovery metadata v2+;
  metadata v1 nodes are accepted with an empty parameter list. Node names
  match with or without a leading `/` (namespaces).
- `param set` discovers the target node, calls its built-in
  `flesh.SetParameter` (`flesh/set_parameter`) service within the total
  timeout budget, and prints `<name> = <canonical value>` on success. The node
  canonicalizes the value for the declared parameter type and immediately
  re-announces discovery metadata so subsequent get/list/dump show the new
  value. Invalid values, unknown parameters, nodes without a parameter
  service, missing nodes/targets and timeouts exit 1; negative numeric values
  are accepted as the value positional; usage errors exit 2.
- `param watch` prints the current canonical value, then one line per change
  observed in live discovery metadata until `--count N` changes (default 1;
  0 = until timeout/interrupt) or `--timeout-ms` expires. `--timeout-ms`
  defaults to 0 (no deadline) for watch; timeout/missing node/parameter exit 1.
  Node names match with or without a leading `/`.
- `topic list` aggregates topics announced by active nodes plus control-plane
  activity, showing type, lane, publisher/subscriber counts, and observed
  frames.
- `topic info` shows topic id, message/schema id, lane, packages, active
  publishers/subscribers (name + id), and frame count. It uses live metadata
  and frame observation, not just source scanning.
- `--timeout-ms 0` is accepted for immediate/nonblocking-style observations
  where applicable; use a few hundred milliseconds when nodes are active.

## Service commands

```sh
flesh service list [--timeout-ms N]
flesh service type <service> [--timeout-ms N]
flesh service info <service> [--timeout-ms N]
flesh service call <service> <Package.Service> <json> [--timeout-ms N]
```

All four read live discovery metadata v6 (default timeout 1300 ms). Version
1/2 nodes are still observed for nodes/topics/params and v3/v4 nodes for their
services; v4+ nodes advertise clients/activity, v5 adds latency, client-side
counters and actions, and v6 adds advertised action clients.

- `list` groups active servers and clients by `(service name, type name,
  schema id)` and prints SERVICE, TYPE, SCHEMA (16-digit hex), SERVERS,
  CLIENTS and CALLS (sum of server calls) columns; conflicting type/schema
  variants appear on separate rows, and client-only services appear with
  SERVERS 0. With no active services or clients it prints
  `No active services found` and exits 0.
- `type` prints only the active `Package.Service` type name when all active
  servers for `<service>` agree. Multiple type names exit 1 with each variant
  listed. The same type name with differing schema ids still prints that type;
  use `info` to see schema disagreements.
- `info` prints the service id and one section per distinct `(type, schema)`
  group with its active servers (node name/id, host, control port, calls,
  deduplicated retries, last caller and last/max latency in microseconds) and
  active clients (node name/id, host, control port and call/ok/error/timeout/
  in-flight counters). Client-only services are shown with zero servers so
  waiting clients remain visible.
- `call` looks up the local `<Package.Service>` definition in `.srv` files from
  the current/active workspace roots, encodes `<json>` using the same field
  naming and JSON encoding rules as `topic pub`, waits for a matching-schema
  server within the total `--timeout-ms` budget, then sends the service frame
  with 100 ms retries and verifies the response. It prints one `field: value`
  line per response field and nothing for an empty response. Missing local
  definition, invalid JSON, no server, schema mismatch, timeout, send failure
  or malformed response exit 1; usage errors exit 2.

## Action commands

```sh
flesh action list [--timeout-ms N]
flesh action info <action> [--timeout-ms N]
flesh action call <action> <Package.Action> <goal-json> [--timeout-ms N] [--cancel-after-ms N]
```

- All three read live discovery metadata v6 (default timeout 1300 ms; action
  call default timeout 3000 ms). Action definitions live in
  `<package>/actions/*.action` with Goal/Result/Feedback sections separated by
  `---`.
- `list` groups active action servers and clients by `(action name, type,
  schema id)` and prints ACTION, TYPE, SCHEMA, SERVERS, CLIENTS, GOALS,
  FEEDBACKS and CANCELS columns; client-only actions appear with zero servers.
  With no active actions or clients it prints `No active actions found` and
  exits 0.
- `info` prints action id, group count and one section per distinct
  `(type, schema)` with active servers (node name/id, host, control port,
  goals, feedbacks, cancels and last caller) plus active clients (node
  name/id, host and control port).
- `call` finds the local `.action` definition, encodes `<goal-json>` using the
  same JSON field rules as `topic pub`/`service call`, waits for a matching
  action schema server within the timeout, sends the goal with 100 ms retries,
  prints each received feedback as `feedback:` plus `field: value` lines, and
  finishes with `status: <Succeeded|Canceled|Aborted|Rejected>` and result
  fields. `--cancel-after-ms N` sends a cancel frame N ms after goal start
  while continuing to wait for the final result. Missing definitions/JSON/
  server, schema mismatch, malformed frames or timeout exit 1; usage errors
  exit 2.

## Topic tools

```sh
flesh topic pub <topic> <Message> <json> [--rate HZ] [--count N]
                 [--lane critical|best-effort] [--peer HOST:PORT]...
                 [--discovery-ms N] [--quiet]
flesh topic echo <topic> [--count N] [--timeout-ms N]
flesh topic hz <topic> [--count N] [--timeout-ms N]
```

- `pub` encodes a message JSON object using the message schema and sends
  control-plane UDP frames continuously at `--rate` (default 1 Hz) until
  interrupted, unless `--count N` limits the number of messages (`--count 1`
  publishes once). Each publish prints a trace line
  `pub <topic> seq=<n> peers=<count> bytes=<payload>` and send failures are
  reported per peer; `--quiet`/`-q` suppresses those per-publish trace lines
  while keeping the final summary. `--lane` defaults to the lane inferred from source
  `advertise`/`subscribe` calls (or `critical`). Peers come from `--peer`,
  `FLESH_PEERS`, or discovery.
- `echo` listens for matching topic frames, decodes known message schemas, and
  prints fields (or raw hex for unknown schemas). `--count 1` reads a single
  message (the former `--once` spelling was removed).
- `hz` prints average receive rate for a topic.
- These tools use the control plane; bulk tensor topics are not published or
  decoded by `topic pub/echo/hz`. `topic echo`/`hz` detect statically declared
  bulk/tensor topics and exit 1 with a clear control-plane-only diagnostic
  instead of waiting for a timeout; `topic pub --lane bulk` likewise reports
  control-lanes-only.

## Completion and version

```sh
flesh completion <bash|zsh|fish>
flesh version / --version / -V
flesh help / --help / -h
```

Every command and subcommand accepts `-h` / `--help` and prints its available
options. The top-level `flesh help` output lists the primary `--` options for
each command. `completion` remains hidden from help and normal completion.

`completion` is intentionally hidden from help and normal tab completion. The
generated scripts call the hidden `__complete` command, which is
position-aware: options are only offered where the corresponding command
parser accepts them (for example, `flesh run` offers build flags before the
node and only `--param` after it), and nothing is offered after `--` or an
already-typed `--help`. It returns:

- commands/subcommands and flags, including `launch` (`--arg`, build flags),
  `param` (`--count`, `--timeout-ms`, `get`/`set`/`watch`/`list`/`dump`),
  `service` (`list`, `type`, `info`, `call`), and `action` (`list`, `info`,
  `call`, `--timeout-ms`, `--cancel-after-ms`);
- `run` packages/nodes and `--param`, plus `launch` packages and launch file
  names (from visible workspaces);
- Message names (including `topic pub <topic>` message types filtered
  to the selected active topic's schema id, falling back to the static
  source-declared topic type when no live schema is cached);
- active node names/ids, active topic names for `topic info`/`echo`/`hz`/
  `pub` (active topics from live discovery metadata/frames only; uncreated
  source-declared topics are not offered), active parameter names for
  `param get/set/watch`, active service names for `service type/info/call`
  (from live discovery metadata including client registrations, with a short
  local cache), active action names for `action info/call`; local
  `Package.Service`/`Package.Action` type names for the second positional;
- partial JSON request payloads for `flesh topic pub` (from the local `.msg`
  message fields), `flesh service call` (from the local `.srv` request
  fields) and `flesh action call` (from the local `.action` goal fields): with
  an empty current word immediately after the message/service/action
  type it offers a complete JSON template with default values (numbers `0`,
  booleans `false`, strings `""`, lists `[]`, nested objects expanded), ready
  to edit; after typing `{`/`{"` it completes field names at the current
  object level (excluding keys already present), nested message fields,
  array-of-message elements, boolean `true`/`false` values, and partial field
  names; empty value slots offer scalar placeholders (`0`, `""`,
  `true`/`false`) or container starts (`{`, `[`) so nested objects and arrays
  can be completed step by step; shell completion mode emits full replacement
  tokens (including a complete single-quoted template) so arguments stay
  valid shell/JSON;
- directory candidates for directory arguments (`build/check/test/list`,
  `workspace add`, `message list/show`, `topic list`).

Install examples:

```sh
# bash
mkdir -p ~/.local/share/bash-completion/completions
flesh completion bash > ~/.local/share/bash-completion/completions/flesh

# zsh (keep ~/.zfunc on fpath before compinit)
mkdir -p ~/.zfunc
flesh completion zsh > ~/.zfunc/_flesh

# fish
mkdir -p ~/.config/fish/completions
flesh completion fish > ~/.config/fish/completions/flesh.fish
```

## State and caches

- Workspace session state lives under `$XDG_RUNTIME_DIR/flesh-workspaces/`
  (fallback `$HOME/.cache/flesh/workspaces/`), keyed by shell session/process
  and validated with process start time.
- Active discovery cache for completion lives at
  `$XDG_RUNTIME_DIR/flesh-active-cache` (fallback `$HOME/.cache/flesh/active-cache`)
  and expires after 2000 ms; it stores nodes, topics, parameters, live
  services from both servers and clients (`service <node-id> <name> <type>`
  lines), and live actions from both servers and clients
  (`action <node-id> <name> <type>` lines).
- Node runtime configuration is read by the core package from `FLESH_*`
  environment variables (`FLESH_ROBOT_ID`, `FLESH_CONTROL_PORT`,
  `FLESH_BULK_PORT`, `FLESH_DISCOVERY_PORT`, `FLESH_PEERS`, `FLESH_PARAMS`).
- `flesh run --param` and `flesh launch` set `FLESH_PARAMS` as a JSON object
  for the child; launch always stages its build workspace under
  `/tmp/.flesh-workspace.blood-tmp-*` and removes it after all children exit.

## Related docs

- Core architecture: `flesh/docs/ARCHITECTURE.md`
- Core user guide and API examples: `flesh/docs/USER_GUIDE.md`
- Deployment: `flesh/docs/DEPLOYMENT.md`
