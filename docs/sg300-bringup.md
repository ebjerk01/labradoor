# Bringing the Cisco SG300-10PP online

**Status (2026-12-11): pending hardware.** The switch is not cabled into the lab yet, so nothing below has been done
and the driver is still untested. netmgmt is ready for it: add it as a device with driver `sg300` (docs/netmgmt.md),
and config backups (`show running-config`), firmware status and the port templates' preview work for it like for the
others once it answers.

The lab has a driver for this switch (`sdk/python/labswitch/drivers/sg300.py`). It has **not been tested against
hardware**: its parsers were written against representative output (`tests/fixtures/sg300/`) based on Cisco's Sx300
CLI guide for firmware 1.4 and public 1.4.11.5 captures, not against output recorded from this unit. Follow these
steps, then record the real output (see the end of this guide) before Labradoor writes to the switch.

## 1. Physical

- **Ports.** gi1–gi8 are copper with PoE+ (802.3at, up to 30 W each). gi9–gi10 are combo ports (copper or SFP) with
  no PoE. Use **gi10 for the uplink** to keep the PoE ports for powered devices.
- **Uplink.** Cable gi10 to a free MikroTik port. Before you plug it in, set the MikroTik port's `poe-out` to `off`
  if it has PoE out. 802.3af/at detection would fail anyway, but there is no reason to rely on it. Make the
  MikroTik port carry the VLANs you want on the switch (an access port in the management VLAN is enough to begin
  with). Make the switch side match in step 3.
- **PoE budget.** The whole switch has **62 W** for PoE. When devices ask for more, the switch cuts power to the
  ports with the lowest `power inline priority` first (critical > high > low, default low). Set `high` on the ports
  that matter, such as an access point. Labradoor shows the budget and current use (`poeBudgetW`, `poeUsedW`) once
  the driver is connected.
- **Factory reset, if needed.** With the switch powered, hold the **Reset** button for about **20 seconds** with a
  paperclip, then let go. A short press only reboots the switch. It comes back with factory settings.

## 2. First login

Factory defaults: user **cisco**, password **cisco**. The management interface (VLAN 1) uses DHCP. If no DHCP server
answers, it falls back to **192.168.1.254/24**. Reach it with a laptop at 192.168.1.x on any port, or find the DHCP
lease on the MikroTik. Open the web UI at that address, or use the console port.

The first login **forces a password change**. The new password must pass the switch's complexity rules: at least 8
characters, mixed character classes, and not the user name. Store it in the lab's password store. It is the human
admin's password, not Labradoor's.

SSH is off by default. Use the web UI or the console for the next steps. The commands below are the CLI form. In the
web UI they are under Administration and Security.

## 3. Configure it for the lab

Replace the `<…>` values. Keep everything that is not about the lab user in the human admin's hands.

```
configure
hostname <sg300-name>                         ! letters, digits, '-'; starts with a letter
interface vlan 1
 ip address dhcp                              ! keep DHCP and add a reservation for the switch's MAC on the router,
exit                                          ! or set a static ip address + ip default-gateway instead
username labradoor password <long random password> privilege 15
ip ssh server
ip ssh pubkey-auth auto-login
crypto key pubkey-chain ssh
 user-key labradoor rsa
  key-string row <the base64 part of the connector's id_rsa.pub>
 exit
exit
lldp run                                      ! optional: neighbours for the lab map (usually on by default)
logging host <graylog address> port <Graylog syslog UDP input port>    ! optional: syslog to Graylog
end
copy running-config startup-config            ! answer Y
```

Notes:

- **Why privilege 15.** On the Sx300 firmware, privilege 15 is the only level that can enter config mode. Levels 1
  and 7 can only read, and the driver has no read-only mode yet. To limit what the account can do, require key login:
  the `labradoor` password is random, stored nowhere else, and never typed. Optionally, a `management access-list` can
  limit SSH to the connector's address. Build it from the console, not over the network, so a mistake can't lock
  you out.
- **`auto-login`** lets a key login go straight to the `#` prompt. Without it, the switch asks for a CLI user name and
  password after the key, and the driver can't answer that prompt.
- **The key must be RSA.** The firmware accepts only `rsa` and `dsa` user keys, so ed25519 won't work. Generate a
  dedicated key on the connector host:
  `ssh-keygen -t rsa -b 2048 -N '' -C labradoor-sg300 -f <connector state dir>/sg300_id_rsa`.
  If `key-string row` refuses the full key on one line, enter plain `key-string`, paste the key, and end with an empty
  line.
- **Pin the host key.** Run `ssh-keyscan -t rsa <switch address> > <connector state dir>/sg300_known_hosts`. Compare
  the fingerprint with `show crypto key mypubkey rsa` on the console. The driver connects only with
  `StrictHostKeyChecking=yes` against that file.
- **Old SSH algorithms.** Firmware 1.4 offers only SHA-1 key exchange and `ssh-rsa`. The driver enables these for this
  one connection only. To test by hand from the connector host:

  ```
  ssh -F /dev/null -i <key> -o IdentitiesOnly=yes -o UserKnownHostsFile=<known_hosts> \
      -o KexAlgorithms=+diffie-hellman-group-exchange-sha1,diffie-hellman-group1-sha1 \
      -o HostKeyAlgorithms=+ssh-rsa -o PubkeyAcceptedAlgorithms=+ssh-rsa labradoor@<switch address>
  ```

  It should land directly at `<sg300-name>#`.
- **Password-only SSH** would need an interactive client that types the password, such as pexpect or paramiko. The
  standard library can't do that, so the driver supports key login only.

## 4. In Labradoor

The plan is for phase 2 to add an **"add device" flow**. It will pick the driver, store the address, user, key and
known_hosts, and add the switch to the lab map, the monitoring (`/metrics/m/netmgmt`) and the config archive (`export_config()`).

**In phase 1 there is no SG300 module or connector yet**, so there is nothing to configure. Once one exists, its
connection is set like any other module's, under Settings → `~/modules` or with
`lab-admin config <module id> host=<address> user=labradoor identity=@<key file> known_hosts=@<file>`. The exact keys
are decided when the connector is built. Changes made through Labradoor stay in the running config until the driver's
`save()` writes them to startup-config. The engine will call it only for kept changes (`caps.save = "explicit"`).

## 5. What is untested

Nothing below has run against an SG300 yet:

- **Every parser's assumptions:**
  - the column layouts of `show interfaces status` / `configuration` / `description`;
  - `show vlan` (VLAN name cut by column position);
  - `show interfaces switchport giN` (the 1.4.11.5 capture and the guide disagree: `Port Mode`/`Ingress UnTagged
    VLAN ( NATIVE )`/`Added by` vs. `Port mode`/`PVID`/`Type`; both are accepted);
  - `show power inline` (the unit row's two "N Watts" values; the per-port State/Status/Priority/Class columns);
  - `show system`, `show version`, `show inventory`, `show mac address-table`.
- **The SSH session:**
  - that `-tt` with prompts waited for one by one works with this firmware's shell;
  - that `terminal width 511` exists (errors on it are ignored);
  - the save question's exact wording. The driver accepts both `(Y/N)[N] ?` and `[yes/press any key for no]`.
- **Command semantics:**
  - the order `speed` → `duplex` → `no negotiation`;
  - what a port's VLANs are right after `switchport mode trunk|general` (assumed: VLAN 1 untagged, nothing else);
  - whether `switchport trunk native vlan` drops the old native VLAN;
  - whether `general allowed vlan add` needs a `remove` before a VLAN switches between tagged and untagged (the
    driver always removes first).
- **The PoE power-cycle:** `never`, 5 s, then `auto`, in two sessions.
- **Description characters:** the driver refuses `"`, `?`, `\` and non-ASCII. The firmware's real set may be wider.

The engine reads the switch back after every write and puts everything back if a field didn't take, so a wrong
assumption fails safely, provided the parsers read correctly. **Check the parsers first.** Run each command from
`READ_CMDS` in `sg300.py`, plus `show interfaces switchport gi1` for one access, one trunk and one general port.
Replace the MACs, serial and names with placeholders, then put the output in `tests/fixtures/sg300/` with a header
saying it was recorded from the unit and which firmware it runs. Run `python3 -m unittest tests/test_labswitch_sg300.py`
again before the first write.
