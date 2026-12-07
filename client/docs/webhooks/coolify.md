# Coolify webhooks

Get Coolify's alerts in an Agent'Ygg conversation: failed deployments, backups and scheduled
tasks, and server alerts. Hand them to an agent with **Wake** on and it reads the failure as
soon as it happens.

Back to [all webhooks](../webhooks.md).

## Set it up

1. In Agent'Ygg, create a webhook with the service **Coolify** and copy its URL.
2. In Coolify: **Notifications > Webhook**, paste the URL and turn it on.
3. **Notification events**: keep what Coolify ticks by default, or change it there.
4. Save, and send the test notification: it shows in the webhook's conversation.

## What to tick

Coolify chooses which events it sends. Its defaults are only the ones that need someone:

| Group | Ticked by default |
|---|---|
| Deployments | Deployment failure |
| Backups | Backup failure |
| Scheduled tasks | Scheduled task failure |
| Resources | Restart limit reached |
| Servers | Docker cleanup failure, Disk usage warning, Server unreachable, Traefik proxy outdated |

Successes (a deployment that worked, a server reachable again) are left out: tick them only on
a webhook without an agent, for the team to follow.

## Good to know

Coolify retries a failed call several times: Agent'Ygg drops the duplicates.
