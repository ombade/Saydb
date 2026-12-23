# 0007: People join a workspace through an invite link

Date: 23 December 2026. Status: decided while building P3-21; the owner reviews it at GATE-3.

Numbered 0007 because two ADRs already carry 0005 and one of them is expected to become 0006.

## Problem

The PRD has workspaces with admins and analysts, and writes that can need a second person to approve. Until now nothing let a second person into a workspace: the first sign-in creates a workspace for that person, and the tests added members with SQL. The dashboard needs a way for an admin to add someone, change their role and remove them.

## Decision

- An admin creates an invite for a role (`POST /v1/invites`). The answer holds a token, `<tenant_id>.<secret>`, shown once. The dashboard turns it into a link, `/join#<token>`; the part after `#` isn't sent to any server, so the token stays out of access logs.
- Whoever opens the link signed in and accepts it (`POST /v1/invites/accept`) joins with the invite's role, and their session switches to that workspace.
- The table `invites` stores a SHA-256 of the secret, not the secret. The secret is 256 random bits, so a fast hash is enough. An invite works once and for seven days; an admin can list open invites and withdraw one.
- Accepting opens the transaction in the tenant named in the token, so the normal row-level policy applies. A token for the wrong tenant finds nothing. Wrong, used and expired tokens get the same 404.
- `GET/PATCH/DELETE /v1/members` list members, change a role, and remove a member with their table grants. The last admin can't be demoted or removed; the admin rows are locked first so two admins can't demote each other at the same moment.
- Each step is audited: `member.invited`, `member.invite_withdrawn`, `member.joined` (the joining person is the actor), `member.role_changed`, `member.removed`.

Not chosen: inviting by GitHub login. A login can be renamed and then belong to someone else, and the API would have to trust a name typed by the admin. A link needs no lookup and works with any sign-in method later.

## Consequences

- Someone who gets hold of a link before the intended person can join. Links expire in seven days and can be withdrawn; the member list shows who joined.
- A person who signs in for the first time through an invite link still gets their own workspace as well, as every first sign-in does.
- The `memberships` policy also shows a person their own rows in other workspaces, so every query in `members.py` names the tenant explicitly; a test checks that changes in one workspace leave the person's other memberships alone.
