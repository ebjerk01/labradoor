# Agent features

Optional parts of the agent, chosen in the setup (`install-agent.sh configure`) and saved as `FEATURES=` in
`/root/.labradoor-agent/install.conf`. `tools/agent/setup.sh` turns each one on or off in the agent VM on every run.

One folder per feature:

| file | used for |
|---|---|
| `feature.conf` | `DESC` (shown in the setup), `NEEDS` (`claude`, `codex` or `both`: skipped unless those CLIs are installed), `DEFAULT` (`on`/`off`) |
| `tools.md` | lines added to the runbook's **Tools** list |
| `runbook.md` | a section appended to the runbook |
| `enable.sh` | run in the VM (as the login user) when the feature is on; must be safe to re-run |
| `disable.sh` | run when it is off; must be safe when it was never on |

To add one: make the folder, add `feature.conf`, then whatever of the other files it needs. Nothing else to register.
