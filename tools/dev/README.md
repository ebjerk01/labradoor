# Development tests for the AI agent add-on

Not needed to install it: `install-agent.sh` does that ([docs/agent.md](../../docs/agent.md)).

| script | where | does |
|---|---|---|
| `test-installer.sh` (+ `test-installer-commands.sh`) | any machine with bash, perl, python3 | runs `install-agent.sh` against a mock Proxmox host (stub `qm`, `pvesh`, `pct`, `ssh` …). Scenarios: reuse, fresh install, IP conflicts, taken VMIDs, wrong machine, token rotation; **each command** runs only its own steps; **each wizard choice**, answered from a file like a person at the terminal; sign-in by subscription or API key (the key never reaches a log); the Labradoor module link; **each extra** alone, all, none (the real `tools/agent/setup.sh` in a throw-away home). Run before every installer commit; add a scenario for each installation bug fixed. |
| `pve-token-test.sh` | agent VM (or `install-agent.sh --full-test`) | proves the token's rights for real: create refused outside the pool, clone the template in the pool, tags after, guest agent IP, ssh, snapshot, CT with nesting; deletes every test guest |
| `spike.sh` + `mcp_echo.py` | agent VM | CLI behaviour: stream-json events, auth source, MCP tools, resume, long tool calls, cancel, Codex sandbox and per-tool MCP approval. Re-run before bumping `tools/install/versions.env`. |

On a test host where nobody can sign in (a throw-away Proxmox), `LABAGENT_NO_SIGNIN=1 bash install-agent.sh check`
runs every check except the sign-in itself and the Claude app connection, and says so.

Results land in `results/` (gitignored). The module and the status page are tested with Labradoor's own suites:
`tests/agent_module.test.mjs`, `tests/test_agent.py`.

## Installation problems found so far, and their fixes

**Rule: every installation problem found is fixed in the repository, and gets a scenario in `test-installer.sh` when
it is about orchestration.** Add it to this table.

| problem | fix |
|---|---|
| npm global install: EACCES on /usr/local | `npm install -g --prefix ~/.local` |
| headless Codex login | `codex login --device-auth`, guided |
| Claude Code updated itself despite pinning | `DISABLE_AUTOUPDATER=1` in settings.json + profile, set before install |
| prompt swallowed by variadic CLI flags | prompt first (`claude -p "<prompt>" …`) in all scripts |
| claude.ai connectors loaded into headless runs | `--strict-mcp-config` with an explicit config |
| apt 401 on the enterprise repo | offer `pve-no-subscription` when apt is needed at all |
| static IP set by hand with netplan | cloud-init `ipconfig0`, conflicts checked first |
| token and CA copied by hand | over ssh stdin, verified, host copy shredded |
| commands run on the wrong machine | host/VM guards in every script; SMBIOS UUID check over ssh |
| installer started in the agent VM: `mkdir: cannot create directory '/root'` | host + root check before anything is written; message names the Proxmox host from the VM's env |
| 403 on create: tags checked outside the pool | no tags at create/clone; set after |
| `keyctl` refused for the token | root@pam only; `nesting=1` is enough, VMs are the default |
| template "200" was an HTTP code; VMID 100 picked | explicit template check; agent guests use 300–399 |
| `curl -k` | Proxmox CA + a certificate name in `PVE_URL` |
| cleanup deleted before the guest had stopped | wait for the stop task |
| apt lock on a fresh VM | wait for `cloud-init status --wait` |
| login offered although Claude was logged in; reason hidden | check output shown; login opened only for "not logged in" |
| terminal broken (`^?`) after the Claude login session; silent 2-min check looked hung | `stty sane` after every interactive session; "checking…" line |
| Claude login check failed over ssh ("no stdin data received"): `claude -p` waited for input | `</dev/null`, stderr kept apart from the JSON |
| asked for bridge/storage with only one possible answer | asks only when there are several candidates |
| `check` ran an outdated validator left on the VM | checks always run the repo's current `vm-validate.sh`, sent over ssh |
| `lab` from the host showed only `[exited]`: tmux started the relative path `.local/bin/lab` after `cd ~/lab` | `lab` re-runs itself by absolute path; a claude error now stays on screen until Enter |
| every small script fix needed the full setup | `install-agent.sh quick`: copy scripts + `lab` to the agent VM, nothing else |
| after an agent session ended abruptly, mouse moves typed garbage into the host shell | host `lab` switches mouse/paste modes off and runs `stty sane` when the session ends |
| a second chat needed tmux key combos (Ctrl+b c) | `lab --new ["request"]` opens another chat as a tmux window; the status bar shows the keys |
| starting Codex directly meant a long ssh command from the host; then it asked about every command | `lab --codex ["request"]`: Codex in its own window as a read-only advisor (never asks; Codex hooks cannot ask the owner and fail open, so it does not change things), ChatGPT login forced |
| owner wants Codex for design, but `lab --codex` is read-only | `ask-codex --design`: Codex writes only in `~/design` (workspace-write, no network, never asks); Claude reviews and deploys; runbook tells the agent to use it for anything visual |
| chats in tmux windows kept closing and were hard to find again | the agent is always reachable from the Claude app (desktop/phone): user service `lab-app` runs `claude remote-control --name <name>` in ~/lab (own tmux server, lingering enabled by the installer); `lab --app` shows it; guard and allow-list apply (tested) |
| two terminals running `lab` always showed the same chat (one tmux session, shared current window) | each terminal attaches through its own grouped view session (removed when it leaves); session `lab` only holds the chats |
| `allow`, `rotate-token`, `update` re-ran the whole setup | every command has its own list of steps (`plan` in `install-agent.sh`); `configure` applies only what changed |
| a saved `custom` setup failed on the next run ("unknown preset 'custom'"), and an empty extras list fell back to the preset's | `custom` starts from `recommended`; saved answers count even when empty |
| `check` printed pages of "ok" | silent when everything passes; only failed lines otherwise (`-v` for all) |
| a new guest at an address a deleted guest had used: ssh refused ("host identification has changed") | `pve-new-vm` forgets the old host key of an address it has just proved free |
| a host whose only storage is `local` (Proxmox installed on plain Debian): the installer stopped in "Proxmox host" without a message | the storage default no longer fails when there is no `local-lvm`/`local-zfs` (found on a clean PVE 9.3; scenario `onlylocal`) |
| the module key came out `-rw-------`: the gateway answered 500 for the module | the installer's `umask 077` travelled into the container through `pct exec`; container commands now run with umask 022, and the link is proved as the gateway's user (scenarios `labradoor_link`, `labradoor_unreadable`) |
| "Proxmox access: read-only" left the pool role in place | a Perl string swallowed `@pve` in `labagent@pve`; the values now go through the environment (found by `check` on a real host) |
| a full run that changed Proxmox access rotated a good token and then failed | the VM's copy of the choices is written with the scripts, before any check reads it (scenario `cmd_full_changes_access`) |
| `allow` saved the list as `100,` | blank lines no longer count as guests |
| `pve` with parameters on a DELETE (`purge=1`) got HTTP 501 | DELETE parameters go in the URL, like GET |
