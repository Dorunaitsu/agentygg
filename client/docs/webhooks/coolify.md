# Coolify webhooks

Get Coolify's deployment results in an Agent'Ygg conversation. Hand failed deployments to an
agent with **Wake** on and it reads the failure as soon as it happens.

Back to [all webhooks](../webhooks.md).

## Filters

| Filter | Keeps |
|---|---|
| Failed deployments | Deployments that failed |
| All deployments | Every deployment, finished or failed |

**Coolify** alone keeps every event Coolify sends, deployments and the others.

## Set it up

1. In Agent'Ygg, create a webhook with the service **Coolify**, keep every event or tick
   **Failed deployments**, and copy its URL.
2. In Coolify: **Notifications > Webhook**, paste the URL and turn it on.
3. Tick the events to send (deployments and the others you want), save, and send the test
   notification.

## Good to know

Coolify retries a failed call several times: Agent'Ygg drops the duplicates.
