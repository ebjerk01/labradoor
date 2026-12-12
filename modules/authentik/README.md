# authentik: users, groups and app access

Shows the people, groups, applications (with their providers) and recent events of an [Authentik](https://goauthentik.io/)
server, and lets the **owner** make the everyday identity changes from lab: create a user, deactivate or re-activate
one, send a recovery link or recovery e-mail, set a password, create a group, add or remove a member, and grant or
revoke an application to a group. Admins can read everything; each change they want becomes an owner approval.

## How it works

```
browser ──/api/m/authentik/…──▶ gateway ──signed──▶ connector (127.0.0.1:8123) ──Bearer token──▶ Authentik API v3
            (routes, roles,           (re-checks owner/approval,     (a service account with an RBAC
             owner_only → approval,    protect list, fixed bodies)    role, NOT a superuser)
             audit log)
```

The connector ([connectors/authentik](../../connectors/authentik/connector.py)) holds the token; the browser never
sees it. Reads keep Authentik's own paths and answer shapes (so other modules that read `ctx.peer('authentik')` keep
working) and come back with `lab_protected` on every user, group and application: the reason lab won't change it, or
`null`.

## What lab never changes

The connector refuses these writes **for the owner too** (change them in Authentik itself):

| always | from the module config |
|---|---|
| the connector's own service account (`users/me` of the token) | `protected_users`: usernames |
| every superuser and every service account | `protected_groups`: group names, and every group below them |
| users that hold RBAC roles directly | `protected_apps`: application slugs whose bindings stay as they are |
| superuser groups, groups that carry RBAC roles, and every group below one of those (members inherit the parent's superuser flag, roles and app access) | |

"Refused" covers deactivating, editing, recovery links/e-mails, passwords and group membership of a protected user;
members and app bindings of a protected group; and the bindings of a protected application. New groups are created
without the superuser flag, without parents and without roles; new users are always `internal` users at path `users`
and can't be put into a protected group.

Also refused, on purpose:

- **Deleting** users or groups: not offered. Deactivate a user instead (reversible); delete in Authentik if you must.
- **Revoking the last group binding** of an application: an application without bindings is open to every Authentik
  user, so lab won't do that silently.
- **A password in an approved request**: an admin's request is stored in lab's approval table until the owner
  decides, so it can't carry a password. Admins ask for a recovery link or e-mail instead.

## Approvals and audit

Every write route is `owner_only` in the manifest: the owner's click runs it (after a confirm for the risky ones),
an admin's click asks the owner once. The gateway writes the audit entry (who, what, result); the connector logs each
change and each refusal too. The recovery-link and set-password routes are also `secret`: the link (a way into that
account) is only shown to the owner, never to an admin whose request the owner approved.

## Setting it up

1. In Authentik, create a **service account** (Directory → Users → Create service account) and an API token
   (intent *API*) for it. Do not make it a superuser.
2. Give it an **RBAC role** with: view/add/change user, view/add/change group, add user to group, remove user from
   group, reset user password, view application, view provider, view/add/delete policy binding, view event. (The
   module never deletes users or groups, so it doesn't need those permissions.)
3. In lab: Settings → `~/modules` → authentik → connection: the server's URL (its own address, e.g.
   `http://authentik:9000`, is fine), the token, and the protect lists. *Test* signs in with the token and says which
   account it is (and warns if it is a superuser).
4. Optional: an Authentik **e-mail stage** (Flows & Stages → Stages) whose uuid goes into *Recovery e-mail stage*:
   that enables "e-mail link" next to "recovery link". The brand needs a recovery flow for either to work.

The connector runs as `lab-connector@authentik` (user `lab-c-authentik`), port 8123, like every connector
([connectors/README.md](../../connectors/README.md)); saving the connection restarts it.

## Demo

`demo/fixtures/authentik.json` is fictional sample data for demo mode (people, a superuser group, a protected group,
a group with RBAC roles, five apps, events).
