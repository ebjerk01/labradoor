# AI agent (lab module `agent`)

Shows the optional AI agent in lab: a Claude Code and/or Codex CLI in a VM of its own that can act on the homelab
([docs/agent.md](../../docs/agent.md)). The module is **read-only**: it does not start, stop or steer the agent.

Not the `ai` module. `ai` is the API-key assistant inside lab that proposes changes for a person to click. The agent
works outside lab, in its own VM, with its own Proxmox token; the two share nothing.

## Backend

One route, `GET /api/status`, to the status page on the agent VM (`tools/agent/features/labradoor/status.py`, user
service `lab-status`, port 8377). It is the module's own backend, so there is no `backend.auth`: the gateway signs
every request with `X-Lab-Auth` (key: `lab-admin keygen agent`), and the page also checks that the request comes
from the lab container's address. No connector, nothing extra runs on the lab host.

```json
{"ok": true, "host": "labradoor-agent", "vmid": 200, "uptime": 86400,
 "ai": [{"id": "claude", "version": "2.1.326", "primary": true}, {"id": "codex", "version": "0.164.0", "primary": false}],
 "auth": "subscription", "mode": "guarded", "safeguards": ["destructive", "exposure", "secrets"], "proxmox": "pool",
 "extras": ["app", "advisor", "problemlog", "labradoor"], "app": {"enabled": true, "running": true, "name": "homelab"}}
```

No token, key or path to one is in the answer. `ui/logic.js` reduces whatever arrives to these fields in these shapes
before any component sees it.

## Setup

The agent installer does it (step "Labradoor module", extra `labradoor`). By hand:

```
lab-admin keygen agent                                   # prints the key once: put it on the agent VM,
                                                         # ~/.config/labagent/labradoor.key (mode 600)
lab-admin config agent url=http://<agent vm>:8377 && systemctl restart lab
```

Until `url` is set the module is "not set up" and nobody sees it.

## UI

- view `~/agent`: VM state and uptime, each AI (version, which one works, sign-in), mode and safeguards, Proxmox
  access, extras, **Open in Claude app** (when the extra `app` is on), and the command that changes the setup
  (`labradoor-agent configure`, on the Proxmox host);
- wall tile: mode, AI, number of extras;
- object panel: a section on the agent VM (the same object as the Proxmox guest: matched by VMID, then by name);
- alerts: status page unreachable while the VM runs, Claude app connection down, mode `full`.

Setting `app_url`: where "Open in Claude app" points (default `https://claude.ai/code`).
