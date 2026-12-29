# Workspace access

Select a workspace in the dashboard or gallery and open **Members and access**. Add an existing organization member, choose their workspace role, and save. Removing access takes effect on subsequent API requests. Already downloaded data remains on the recipient’s device.

| Role | Scope |
| --- | --- |
| Organization admin | All spaces and unassigned surveys in the organization |
| Workspace admin | Manage members and space settings, plus editor access |
| Workspace editor | Create, edit, publish, and move surveys to writable destinations |
| Workspace viewer | Read surveys, reports and response exports within the space |

An organization viewer cannot gain write privileges through a workspace. Organization admins are implicit members. Space admins cannot edit their own grant. Removing an organization membership deletes its grants.

Unassigned surveys are visible only to the creator and organization admins. Only those users may return a survey to unassigned. Templates follow their source survey’s visibility. Public response links continue to follow publication and invitation settings independently of staff access.

Migration 0011 restores the creator grant from the space creation audit record when the creator is still an organization member. For spaces without a recorded creator, an organization admin must assign members. Before rollout, identify teams that previously relied on organization-wide visibility and assign their grants after migration.
