# Permission and Access-Control Matrix

## Roles

| Role | Documents | Users/departments | Configuration | Confidential content |
|---|---|---|---|---|
| Super Administrator | Manage metadata only unless granted | Yes, organization scope | Global settings | No implicit access |
| Organization Administrator | Manage authorized documents | Within grant | Organization scope | Only explicit grants |
| HR Administrator | HR and authorized HR records | HR scope if granted | Limited | Explicit HR/document grants |
| Department Manager | Authorized department documents | Team scope if granted | Limited | No automatic HR access |
| Regular Employee | Authorized chat/search documents | Own profile | No | Role/department/user/ownership grants only |
| Custom Role | Explicit permission grants | Explicit permission grants | Explicit permission grants | Never inferred |

## Initial system-role grants

| Permission | Organization administrator | HR administrator | Department manager | Employee |
|---|---:|---:|---:|---:|
| Organization read/manage | Yes | Read | Read | Read |
| Department read/manage | Yes | Read | Read | Read |
| Organization-wide member directory read/manage | Yes | Read | No | No |
| Assigned department roster | All | All | Assigned departments only | Own membership only |
| Custom roles read/manage/assign | Yes | No | No | No |
| Audit history read | Yes | No | No | No |
| Document content read | **No** | **No** | **No** | **No** |
| Document lifecycle/permissions manage | **No** | **No** | **No** | **No** |

The document-related permission keys exist in the catalog for later phases, but are not assigned by default. Document-level access remains a separate explicit authorization decision.

Organization administrators can suspend, reactivate, or revoke eligible memberships through the protected status RPC. They cannot change their own membership or change/remove another organization administrator through these controls. Audit history requires the explicit `audit.read` permission; audit rows contain event metadata rather than document contents.

## Document classifications

| Classification | Default scope |
|---|---|
| PUBLIC | Organization-visible or explicitly public by policy |
| INTERNAL | Active employees |
| DEPARTMENTAL | Matching department or explicit grant |
| HR_CONFIDENTIAL | Authorized HR/management grants only |
| MANAGEMENT_CONFIDENTIAL | Explicit management/owner grants only |
| PERSONAL_CONFIDENTIAL | Owner and explicitly authorized HR/users |
| RESTRICTED | Explicit allow rules only |

Default is deny. A matching deny always wins over allow. Time-limited grants expire server-side, and ownership is not a tenant bypass.
