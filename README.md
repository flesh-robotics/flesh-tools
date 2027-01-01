# Flesh Tools

Compiled Blood tools for Flesh:

- `pulsec/` — Pulse (`.pulse`) message compiler library
- `flesh/` — `flesh` workspace CLI (`build`, `check`, `test`, `run`, `list`, `pulse`, `topic`, `node`, `workspace`, `completion`, `version`)

These tools are std-only (plus each other) and do not depend on the core
`flesh` package. `workspace.blood` groups both packages.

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
completion; it only generates the scripts above. Active `node info` and
`topic info` completion comes from live discovery metadata (with a short
local cache). Directory arguments (`build`/`check`/`test`/`list`,
`workspace add`, `pulse list`/`show`, and `topic list`) complete directories
and keep completing into subdirectories without inserting a space in bash,
zsh, and fish.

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
package. `flesh list`, `flesh pulse`, `flesh topic`, and completion use the
same active workspace list; with none loaded, behavior falls back to
current-directory workspace discovery.

## Tests

```sh
python3 -m unittest discover -s tests -v
```

Set `FLESH_BIN` to test a specific binary, or put `flesh` on `PATH`.

The core middleware lives in `flesh-robotics/flesh`; examples live in
`flesh-robotics/flesh-examples`.
