# The AI agent (optional add-on)

Labradoor's `ai` module is a chat inside the dashboard: it reads your lab as you and **proposes** changes, and a
person clicks to run them. The AI agent is the other half, for people who want it: a **Claude Code and/or Codex CLI
in a VM of its own** that can act on the homelab (install a service, fix a container, look into an outage), inside
limits that Proxmox and a guard hook enforce. You talk to it in a terminal (`lab`) or from the Claude app.

It is an add-on. Nothing in Labradoor depends on it, the `ai` module is untouched, and an installation that says no is
the Labradoor it always was (the bundled module `agent` then stays one more entry that is "not set up", like every
other module you don't use).

| part | where | what |
|---|---|---|
| installer | `install-agent.sh`, `tools/installer/`, `tools/install/` | runs on the Proxmox host; creates the VM, the Proxmox token, the CLIs, the workspace |
| agent tools | `tools/agent/` | copied to the VM: the `lab` command, the guard hook, the runbook, `pve`, `pve-new-vm`, the extras |
| module | `modules/agent/` | shows the agent in Labradoor (read-only): VM state, AI and mode, extras, Claude app link |
| tests | `tools/dev/test-installer.sh`, `tests/agent_module.test.mjs`, `tests/test_agent.py` | mock Proxmox host, module logic, status page |

## Install

**With Labradoor.** After a fresh install, `install.sh` asks one question:

```
Add the AI agent? [y/N]:
```

Enter means no. Yes runs the agent's installer from the release that `install.sh` has just verified (it is unpacked to
`/root/.labradoor-agent/installer` on the Proxmox host; nothing is run from inside the container). Unattended:
`install.sh --yes --agent`. On a host where Labradoor is installed already: `install.sh --reinstall --agent`.

**On its own** (no Labradoor needed), from a clone, as root on the Proxmox host:

```
git clone https://github.com/ebjerk01/labradoor && bash labradoor/install-agent.sh
```

### What it creates

- a Proxmox user `labagent@pve` with an API token: full rights in the resource pool `agent`, **read-only** everywhere
  else (or read-only everywhere, if you choose that);
- a Debian 13 cloud-init template (VMID 9000, or the next free id) in pool `agent`, and the **agent VM** (2 cores,
  4 GB, 32 GB by default; DHCP or a static address). The agent VM itself is outside the pool: the agent cannot
  stop, change or delete the machine it runs in;
- in the VM: Claude Code and/or Codex at pinned versions (`tools/install/versions.env`), the workspace `~/lab`
  (runbook, permissions, guard hook, notes), the commands `lab`, `pve`, `pve-new-vm`;
- on the host: the commands `lab` (opens the agent over ssh) and `labradoor-agent` (this installer), the answers in
  `/root/.labradoor-agent/install.conf` (no secrets) and a log next to it;
- optionally: nightly Proxmox backup jobs for the agent VM, its pool and the Labradoor container (if there is one).

It never touches a guest it did not create, and re-running it is safe: it reuses what exists and continues where an
earlier run stopped.

## The wizard

The first run asks how you want it. **Enter takes the recommended setup**; `Custom` asks everything.

| preset | AI | mode | extras | backups |
|---|---|---|---|---|
| `recommended` | Claude Code + Codex (Claude works, Codex advises) | guarded | app, advisor, designer, problemlog, labradoor | nightly |
| `cautious` | Claude Code | ask | problemlog, labradoor | nightly |
| `lookonly` | Claude Code | read-only, Proxmox token read-only | problemlog, labradoor | nightly |
| `minimal` | Claude Code | guarded | none | off |

| choice | key | values |
|---|---|---|
| which AI, and which one `lab` opens | `AI`, `PRIMARY` | `both`, `claude`, `codex`; `claude` or `codex` |
| sign-in | `AUTH` | `subscription` (a login link; Claude Pro/Max, ChatGPT) or `apikey` (pay per use) |
| how much it may do without asking | `PERMS` | `guarded` (works on its own, asks before the safeguards), `ask` (asks before every command or file change), `readonly` (looks and proposes), `full` (never asks) |
| which safeguards ask | `SAFEGUARDS` | any of `destructive`, `exposure`, `secrets` |
| Proxmox access | `PVE_ACCESS` | `pool` (its own VMs in pool `agent`) or `readonly` |
| extras | `FEATURES` | a comma list from the table below, or empty |
| backups | `BACKUPS`, `BACKUP_TIME`, `KEEP_BACKUPS` | `on`/`off`, `02:30`, `3` |
| VMIDs for the VMs it creates | `VMID_MIN`, `VMID_MAX` | `300`–`399` |

Without a terminal (or with `-y`) it takes `--preset=NAME` (default `recommended`), a file of answers
(`--config=FILE`, `KEY=value` lines) or the keys above as environment variables:
`AI=codex PERMS=readonly FEATURES= BACKUPS=off bash install-agent.sh -y`.

**API keys** (`AUTH=apikey`) are typed at a hidden prompt, or read from the files named in `ANTHROPIC_API_KEY_FILE` /
`OPENAI_API_KEY_FILE`. They travel over ssh stdin to the VM (`~/.config/labagent/anthropic.key`, mode 600, used
through Claude Code's `apiKeyHelper`; Codex stores its own with `codex login --with-api-key`). They are never an
argument, never in the log, never on screen, and the guard treats the files as credentials.

### Extras

Each one can be left out; the rest works without it.

| extra | needs | what |
|---|---|---|
| `app` | Claude Code, subscription sign-in | chat with the agent from the Claude app (Claude Code Remote Control as a user service) |
| `advisor` | both AIs | `ask-codex`: Claude asks Codex for a second opinion (read-only sandbox, no network) |
| `designer` | both AIs | `ask-codex --design`: Codex designs pages and dashboards in `~/design`, Claude deploys them |
| `problemlog` | | every outage or mistake gets an entry in `notes/incidents.md` |
| `notesgit` | | commit `~/lab` every 10 minutes and push it to a git remote you give |
| `uplink` | | log internet outages to `notes/network-events.md` |
| `labradoor` | a Labradoor with the module `agent` | the agent's read-only status page for the dashboard (below) |

An extra is a folder in `tools/agent/features/` (`feature.conf`, optional `enable.sh`, `disable.sh`, `runbook.md`,
`tools.md`); `tools/agent/features/README.md` explains how to add one.

## Commands

On the Proxmox host, as root. Each command runs only its own steps.

| command | does |
|---|---|
| `labradoor-agent` (= `bash install-agent.sh`) | the full setup: install, resume or repair |
| `labradoor-agent configure` | the wizard again, then **only what changed** is applied (a new mode rewrites the workspace; backups off only disables the jobs; …) |
| `labradoor-agent check` | read-only checks. **Prints nothing and exits 0 when everything is fine**; otherwise the failed lines and exit 1 (`-v`: every line) |
| `labradoor-agent quick` | copy the scripts and the `lab` command to the VM (seconds) |
| `labradoor-agent update` | update the CLIs to the pinned versions (`git pull` first in a clone) |
| `labradoor-agent allow 105,nas` | let the agent log in (ssh, root) to these **existing** guests, by id or name; Proxmox stays read-only for them. `allow` lists them, `allow none` takes all access back, `--allow=105` sets the list to exactly that |
| `labradoor-agent rotate-token` | replace the agent's Proxmox token |
| `lab`, `lab "install n8n"` | open the agent (on the host over ssh, or in the VM); `lab --new`, `lab --codex`, `lab --app` |

## Safeguards

1. **Proxmox enforces the outer limit.** The token can create and manage guests in pool `agent` and read everything
   else. It cannot start, stop, change or delete any other guest, and has no access to users, ACLs or storage config.
2. **The guard hook** (`tools/agent/guard.py`, a Claude Code `PreToolUse` hook) makes Claude ask you before: deleting
   guests, disks, volumes, databases or snapshots; opening anything to the internet (tunnels, funnels); reading
   credential files. It is a pattern list, not a sandbox: the hard limits are the token's rights and the credentials
   the agent does not have (no router, no DNS provider, no Labradoor account).
3. **Codex has no hook that can ask**, so when Codex is the one that works, its sandbox is the limit (`guarded`: may
   write in `~/lab` and use the network; anything else asks). As an advisor it is read-only and never asks.
4. Existing guests are closed to it until you run `allow`.

The agent has no access to Labradoor: no account, no module credentials, no route through the gateway.

## The module `agent`

`modules/agent` shows the agent in the dashboard: a wall tile, a page `~/agent` (VM state, each AI with its version
and which one works, sign-in, mode and safeguards, extras, an **Open in Claude app** link, and the command that
changes the setup), a section in the VM's object panel (the same object as the Proxmox guest when that module is set
up), and alerts when the status page is unreachable, the Claude app connection is down, or the mode is `full`.

It is read-only and has one route, `GET /api/status`, to a small status page on the agent VM
(`tools/agent/features/labradoor/status.py`, user service `lab-status`, port 8377). That page answers only requests
signed by the gateway (`X-Lab-Auth`, the module's own key) and coming from the Labradoor container's address, and its
answer holds setup choices and versions: no token, no key, no path to one. There is no connector, nothing runs in
the Labradoor container, and the module cannot make the agent do anything.

The installer's step "Labradoor module" (extra `labradoor`) wires it when it finds a Labradoor container on the node:
`lab-admin keygen agent` (only when there is no key yet), the key piped to the VM, `lab-admin config agent
url=http://<agent vm>:8377`, the gateway restart `lab-admin` asks for, and one signed test request. By hand: the
same three commands, then put the key in `~/.config/labagent/labradoor.key` (mode 600) on the VM and run
`labradoor-agent quick`.

Until that happens the module is "not set up": nobody sees it outside Settings → `~/modules`.

## Turning it off

- **The dashboard part only:** switch the module `agent` off in Settings → `~/modules` (or clear its address:
  `lab-admin config agent --clear url`), and run `FEATURES=<the list without labradoor> labradoor-agent configure`,
  which stops and removes the status page on the VM.
- **Stop the agent for a while:** shut the agent VM down in Proxmox. Nothing else depends on it.
- **Remove it completely** (on the Proxmox host; the VMs in pool `agent` are yours to keep or delete first):

  ```
  qm stop <agent vmid> && qm destroy <agent vmid> --purge      # the agent VM
  qm destroy <template vmid>                                   # the Debian 13 template
  pveum user token remove labagent@pve lab; pveum user delete labagent@pve
  pveum role delete LabAgent; pveum pool delete agent          # the pool must be empty
  rm -rf /root/.labradoor-agent /usr/local/bin/lab /usr/local/bin/labradoor-agent
  ```

  and delete the backup jobs whose comment starts with `labradoor-agent:` under Datacenter → Backup.

## Secrets

The Proxmox token, API keys and the module key move over ssh stdin and live only in mode-600 files on the VM
(`~/.config/labagent/`). None of them appears on screen, in the log or on a command line; the host copy of a new
token is shredded once the VM has it. `install.conf` holds answers only.

## Tests

```
bash tools/dev/test-installer.sh        # a fake Proxmox host: every command, every wizard choice, every extra
node tests/agent_module.test.mjs        # the module: manifest, logic, package build
python3 -m unittest tests.test_agent    # the status page (signed requests only), the manifest in the gateway
```

`tools/dev/README.md` lists the installation problems found so far and their fixes; each one that is about
orchestration has a scenario in `test-installer.sh`.
