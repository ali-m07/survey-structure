# Permission matrix

Server-side authorization is enforced in `services/3-survey_engine_service/app/surveys/apis/access.py` and each view. The browser only hides controls; it is never the authority.

## Implemented roles and scope rules (at commit 964fc2c)

| Capability | Org admin | Org editor | Org viewer | Space admin | Space editor | Space viewer | Personal survey (creator) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Create / edit organization members | yes | no | no | no | no | no | no |
| Manage spaces (create, rename, delete empty, move surveys) | yes | no | no | yes | no | no | — |
| Assign / remove space members | yes (as space admin) | no | no | yes | no | no | — |
| View surveys in a space | yes | only spaces where granted | only spaces where granted | yes | yes | yes | yes (own surveys) |
| Create / edit surveys (draft only) | yes | in granted spaces + own personal | no | yes | yes | no | own |
| Publish / close / duplicate / restore revision | yes | in granted spaces | no | yes | yes | no | own |
| View analytics / cross-tab / metrics | yes | yes (read scope) | yes (read scope) | yes | yes | yes | own |
| Export CSV/XLSX/PDF/metrics | yes | yes | yes | yes | yes | yes | own |
| View raw responses (submissions, answers, explorer, response detail) | yes | yes | yes (read scope) | yes | yes | yes | own |
| View participant identity (emails, tokens, tracking) | yes | yes (write scope) | no (403) | yes | yes | no | own |
| Import participants / invitations / send | yes | yes (write scope) | no | yes | yes | no | own |
| Manage webhooks, rotate secrets, replay | yes | yes (write scope) | no | yes | yes | no | own |
| View / write comments | yes | yes | read; comment only if `settings.allow_viewer_comments` | same as org role | same as org role | same as org role | same as org role |
| Set draft review status | yes | yes | no | yes | yes | no | own |
| Question bank read | yes (org) | yes (org) | yes (org) | same | same | same | — |
| Question bank write / delete | yes | yes | no (403) | same | same | same | — |
| Edit translations | yes | yes | no | yes | yes | no | own |

Notes:

- Organization role caps space role: an org `viewer` stays a viewer even if a space grant says `editor` (`_space_scope`). Space admin is not a licence to see responses of confidential cycles (future cycle policy will refine this).
- A survey without a space is visible only to its creator and organization admins; `created_by_id` is the owner. Surveys without an owner need an explicit audited owner-assignment path (planned, see backlog A1-4).
- `allowed_surveys(request, write=False)` grants read scope; `write=True` excludes org viewers and space viewers.

## Implemented in A1 slice

`permissions` JSON overrides are stored on `Membership` and `SpaceMembership` (migration `0021_membership_permissions_spacemembership_permissions`). Defaults are defined in `apis/access.py` (`ORG_ROLE_DEFAULTS`, `SPACE_ROLE_DEFAULTS`):

- Org `admin`: all 10 keys. Org `editor`: all except `manage_space`, `manage_members`, `manage_integrations`. Org `viewer`: `view_analytics`, `view_responses`, `export`.
- Space `admin`: all 10 keys. Space `editor`: `edit_surveys`, `publish_surveys`, `view_invitations`, `view_analytics`, `view_responses`, `view_identity`, `export`. Space `viewer`: `view_analytics`, `view_responses`, `export`.
- Integration management (`manage_integrations`) is admin-only by default, matching the previous `admin()` check on webhook endpoints; an admin can grant it to an editor explicitly.
- Effective permissions: org defaults overridden by `membership.permissions`; for a space-scoped survey, intersected with space defaults overridden by `space_membership.permissions` (non-admin members need a space grant). Space overrides can only narrow what the org role allows; stored space overrides that try to grant a key the org role lacks are dropped. Org admins keep the full admin space role as in `_space_scope`; a membership override can still revoke keys for them.
- `allowed_surveys()` is unchanged for compatibility; individual endpoints call `require_permission()` / `require_org_permission()`: analytics/statistics/funnel/cross-tab → `view_analytics`; exports → `export`; raw responses and response detail → `view_responses`; tracking and participants → `view_identity`; publish/close/duplicate/restore → `publish_surveys`; authoring actions, translations, review, question bank writes and draft CRUD → `edit_surveys`; participant import, import preview and invitations → `view_invitations` (import, preview and link export also require `view_identity`); webhook writes, rotate, replay and test → `manage_integrations`; org member administration → `manage_members`.
- Admin API: `GET /api/v1/survey/members/` returns `permissions` and `effective_permissions` per member; `POST /api/v1/survey/members/` accepts optional `permissions`; `POST /api/v1/survey/members/{id}/permissions/` stores validated overrides and audits `update.membership_permissions` with the changed keys. `POST /api/v1/survey/spaces/{id}/members/` accepts optional `permissions` for the grant. Admins may override their own `manage_members`, but the role itself is unchanged.

## Planned role separation (product brief §3)

The current three-role model conflates sensitive capabilities. The A1 slice introduces explicit per-membership permissions (`permissions` JSON on `Membership` and `SpaceMembership`) with these keys, defaulting to the compatibility mapping above and overridable by an organization admin:

| Permission key | Controls |
| --- | --- |
| `manage_space` | Create/rename/delete spaces, move surveys, manage space members |
| `manage_members` | Organization member administration |
| `edit_surveys` | Create/edit drafts and structure |
| `publish_surveys` | Publish, close, duplicate, restore |
| `view_invitations` | Participant identity, tracking, invitation status |
| `view_analytics` | Aggregate analytics, cross-tab, metrics, funnel |
| `view_responses` | Raw submissions/answers/explorer |
| `view_identity` | Participant emails/tokens, identity linkage |
| `export` | Download CSV/XLSX/PDF/links exports |
| `manage_integrations` | Webhooks, secrets, replay |

Planned product roles from §3 (platform admin, designer, cycle manager, rater, subject, manager/coach, analyst, privacy reviewer, auditor, case owner) will map onto these permissions plus cycle-scoped role bindings when the evaluation entities exist.

## Test coverage

- `test_space_access.py`, `test_spaces.py`, `test_space_members.py` — space/tenant scoping and role caps.
- `test_question_bank.py`, `test_comments.py`, `test_response_explorer.py`, `test_webhooks_console.py`, `test_revisions.py`, `test_reorder.py` — cross-tenant 404 and role 403 checks.
- `test_permissions.py` (A1 slice) — permission overrides, compatibility defaults, audit on change.
