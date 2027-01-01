# `flesh` CLI reference

The `flesh` binary is the workspace CLI shipped by `flesh-tools`. It wraps
Blood builds/runs, compiles `.pulse` messages through `pulsec`, manages
per-terminal workspace underlays, and provides live node/topic inspection.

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
flesh run   [blood run flags...] <package> <node> [-- args...]
flesh list  [DIR]
```

- `build`/`check`/`test` discover packages recursively under `DIR` (default
  `.`), regenerate `.pulse` files into each package's `build/generated/`, order
  packages by dependencies, and invoke Blood from the package directory.
- `run` resolves `<package> <node>` from active workspaces (or the current
  workspace when none are loaded), runs run-flag parsing, stages underlays when
  needed, and launches the entry with the remaining arguments.
- The legacy `flesh run <entry-symbol>` form is also accepted.
- `list` prints discovered packages and their paths.

Common build flags are forwarded to Blood, including `--dev`, `--release`,
`--offline`, `--symbols`, and `--target <triple>`.

## Pulse commands

```sh
flesh pulse list [DIR]
flesh pulse show <Message> [DIR]
```

Lists or prints `.pulse` definitions and their computed schema ids. With no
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
```

- `node list` and `node info` report the node name, robot id, host, UDP
  control/TCP bulk ports, freshness, and published/subscribed topics from the
  node's live discovery metadata. IDs may be decimal or `0x` hex.
- `topic list` aggregates topics announced by active nodes plus control-plane
  activity, showing type, lane, publisher/subscriber counts, and observed
  frames.
- `topic info` shows topic id, message/schema id, lane, packages, active
  publishers/subscribers (name + id), and frame count. It uses live metadata
  and frame observation, not just source scanning.
- `--timeout-ms 0` is accepted for immediate/nonblocking-style observations
  where applicable; use a few hundred milliseconds when nodes are active.

## Topic tools

```sh
flesh topic pub <topic> <Message> <json> [--rate HZ] [--count N]
                 [--lane critical|best-effort] [--peer HOST:PORT]...
                 [--discovery-ms N]
flesh topic echo <topic> [--once | --count N] [--timeout-ms N]
flesh topic hz <topic> [--count N] [--timeout-ms N]
```

- `pub` encodes a Pulse JSON object using the message schema and sends
  control-plane UDP frames. `--lane` defaults to the lane inferred from source
  `advertise`/`subscribe` calls (or `critical`). Peers come from `--peer`,
  `FLESH_PEERS`, or discovery.
- `echo` listens for matching topic frames, decodes known Pulse schemas, and
  prints fields (or raw hex for unknown schemas).
- `hz` prints average receive rate for a topic.
- These tools use the control plane; bulk tensor topics are not published or
  decoded by `topic pub/echo/hz`.

## Completion and version

```sh
flesh completion <bash|zsh|fish>
flesh version / --version / -V
flesh help
```

`completion` is intentionally hidden from help and normal tab completion. The
generated scripts call the hidden `__complete` command, which returns:

- commands/subcommands and flags;
- `run` packages and nodes (from active workspaces or cwd);
- Pulse/message and topic names;
- active node names/ids and active topic names for `node info`/`topic info`
  (from live discovery metadata with a short local cache);
- directory candidates for directory arguments (`build/check/test/list`,
  `workspace add`, `pulse list/show`, `topic list`).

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
  and expires after 2000 ms.
- Node runtime configuration is read by the core package from `FLESH_*`
  environment variables (`FLESH_ROBOT_ID`, `FLESH_CONTROL_PORT`,
  `FLESH_BULK_PORT`, `FLESH_DISCOVERY_PORT`, `FLESH_PEERS`).

## Related docs

- Core architecture: `flesh/docs/ARCHITECTURE.md`
- Core user guide and API examples: `flesh/docs/USER_GUIDE.md`
- Deployment: `flesh/docs/DEPLOYMENT.md`
