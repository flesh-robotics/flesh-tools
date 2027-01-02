# Flesh Tools

Compiled Blood tools for Flesh:

- `msgc/` — `.msg` message, `.srv` service and `.action` action compiler library
- `flesh/` — `flesh` workspace CLI (`build`, `check`, `test`, `run`, `launch`, `list`, `message`, `topic`, `node`, `param`, `service`, `action`, `doctor`, `graph`, `metrics`, `workspace`, `completion`, `version`)

These tools are std-only (plus each other) and do not depend on the core
`flesh` package. `workspace.blood` groups both packages.

`msgc` supports cross-package field types in `.msg`/`.srv`/`.action`
definitions (`std_msgs.Header` or `std_msgs/Header`, normalized to the dotted
form in generated Blood code and schema ids) and zero-field messages such as
`Empty`. `flesh message list/show` search active workspaces, so standard
packages from `flesh-msgs` (`std_msgs`, `std_srvs`, `geometry_msgs`,
`sensor_msgs`, `nav_msgs`) are discovered once loaded with `flesh workspace
add`.

## Build / install

Requires Blood 0.0.28 on `PATH` and Clang 16 or newer.

From the repository root:

```sh
blood check
mkdir -p ~/.local/bin
blood build flesh.main -o ~/.local/bin/flesh
flesh --version
```

`flesh` is then available natively. Shell completion is dynamic; install it
for your shell:

```sh
# bash
mkdir -p ~/.local/share/bash-completion/completions
flesh completion bash > ~/.local/share/bash-completion/completions/flesh
source ~/.local/share/bash-completion/completions/flesh

# zsh (keep ~/.zfunc on fpath before compinit)
mkdir -p ~/.zfunc
flesh completion zsh > ~/.zfunc/_flesh

# fish
mkdir -p ~/.config/fish/completions
flesh completion fish > ~/.config/fish/completions/flesh.fish
```

The hidden `flesh completion` helper is not offered in help or tab
completion; it only generates the scripts above. Active `node info`,
`topic info`, `param`, `service`, and `action` completion comes from live
discovery metadata, including client-only services and actions (with a short
local cache). `flesh param watch` receives event-driven parameter changes, `flesh action`
drives streaming actions and active-goal cancellation, `flesh topic pub/echo`
handles control messages and bulk `Tensor` JSON, and live metadata v7 adds
service latency/client counters, action activity, active action clients,
active goals and action client counters. Service/action calls fragment
payloads above 60,000 bytes up to 1 MiB. Launch v2 supports boolean
conditions, readiness-gated `depends_on` startup, lifecycle/readiness hooks,
log levels/redirection/rotation, per-exit respawn policies and graceful
shutdown windows. `flesh doctor`, `flesh graph` and `flesh metrics` provide
runtime diagnostics, communication-graph inspection and aggregate metrics,
with JSON output modes across inspection commands.
`flesh topic pub --quiet` suppresses per-publish trace lines. Directory
arguments (`build`/`check`/`test`/`list`, `workspace add`, `message list`/
`show`, and `topic list`) complete directories and keep completing into
subdirectories without inserting a space in bash, zsh, and fish.

## Per-terminal workspaces

`flesh workspace` lets each terminal load one or more workspaces independently,
without sourcing a shell setup script:

```sh
flesh workspace add /path/to/workspace   # highest priority, repeatable
flesh workspace list
flesh workspace remove /path/to/workspace
flesh workspace clear
```

The active list is keyed to the current shell process, so different terminal
windows, tmux panes, or SSH sessions do not share it. When workspaces are
loaded, `flesh run <package> <node>` searches them in priority order from any
working directory and runs the matching entry in the workspace that owns the
package. `flesh list`, `flesh message`, `flesh topic`, and completion use the
same active workspace list; with none loaded, behavior falls back to
current-directory workspace discovery.

Active workspaces also act as source underlays for `flesh build`,
`flesh check`, `flesh test`, and `flesh run`: a target package dependency
declared by name only resolves from the target workspace first, then from the
loaded workspaces in priority order. When a cross-workspace dependency is
needed, `flesh` stages the dependency closure in a temporary Blood workspace,
runs Blood there, and writes generated messages and binaries back to the
original target packages. Underlay workspaces are never modified, and
underlay packages are not built as outputs. This lets dependent workspaces
such as `flesh-examples` drop the `vendor/flesh` submodule:

```sh
flesh workspace add /path/to/flesh-core
flesh build
```

## Tests

```sh
python3 -m unittest discover -s tests -v
```

Set `FLESH_BIN` to test a specific binary, or put `flesh` on `PATH`.

The core middleware lives in `flesh-robotics/flesh-core`; examples live in
`flesh-robotics/flesh-examples`. The ecosystem meta-repository
`flesh-robotics/flesh` lists all repositories in `flesh.repos` and builds them
together with `build_all.sh`.

## Documentation

- Full CLI reference: `docs/CLI_REFERENCE.md`
- Core architecture: `flesh-robotics/flesh-core/docs/ARCHITECTURE.md`
- Core user guide: `flesh-robotics/flesh-core/docs/USER_GUIDE.md`

