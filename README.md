# Flesh Tools

Compiled Blood tools for Flesh:

- `pulsec/` — Pulse (`.pulse`) message compiler library
- `flesh/` — `flesh` workspace CLI (`build`, `check`, `test`, `run`, `list`, `pulse`, `topic`, `node`, `completion`, `version`)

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
local cache).

## Tests

```sh
python3 -m unittest discover -s tests -v
```

Set `FLESH_BIN` to test a specific binary, or put `flesh` on `PATH`.

The core middleware lives in `flesh-robotics/flesh`; examples live in
`flesh-robotics/flesh-examples`.
