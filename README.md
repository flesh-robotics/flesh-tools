# Flesh Tools

Compiled Blood tools for Flesh:

- `pulsec/` — Pulse (`.pulse`) message compiler library
- `flesh/` — `flesh` workspace CLI (`build`, `check`, `test`, `run`, `list`, `pulse`, `topic`, `node`, `completion`)

These tools are std-only (plus each other) and do not depend on the core
`flesh` package. `workspace.blood` groups both packages.

## Build / install

Requires Blood 0.0.28 on `PATH`.

```sh
cd flesh
blood build flesh.main -o ~/.local/bin/flesh
```

`flesh` is then available natively. Shell completion:

```sh
mkdir -p ~/.local/share/bash-completion/completions
flesh completion bash > ~/.local/share/bash-completion/completions/flesh
source ~/.local/share/bash-completion/completions/flesh
```

The core middleware lives in `flesh-robotics/flesh`; examples live in
`flesh-robotics/flesh-examples`.
