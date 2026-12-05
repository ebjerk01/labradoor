## Existing guests (not yours)
Read-only through the API: you cannot start, stop, reconfigure, snapshot or delete them. The owner can open some of
them to you (`install-agent.sh --allow=…`): they are listed in `~/.config/labagent/guests` (`VMID name IP user`) and
`ssh <name>` logs you in as root. Inside them: back up what you change first (`cp -a FILE FILE.bak-$(date +%F)`, or
`docker compose` files and volumes), change the minimum, verify the service, report what changed and how to undo it.
Guests not in that list: read through the API only, and tell the owner what you would change.

