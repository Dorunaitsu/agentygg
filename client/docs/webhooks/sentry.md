# Sentry webhooks

Get Sentry alerts in an Agent'Ygg conversation: the error, where it happened, its level, the
environment and a link to the issue, at the top of each message. Hand them to an agent with
**Wake** on and it starts on the error as soon as it happens.

Back to [all webhooks](../webhooks.md).

## Set it up

1. In Agent'Ygg, create a webhook with the service **Sentry** and copy its URL.
2. In Sentry: **Settings > Integrations > Custom Integrations > Create New Integration >
   Internal Integration**.
3. Name it, paste the URL in **Webhook URL**, turn on **Alert Action**, leave the headers and
   permissions as they are, and save.
4. In the **Monitors > Alerts** menu, create an alert (for example, "A new issue is created" on
   your projects) or open one, and add the action that notifies through your integration.
5. Send the alert's **test notification**: it shows in the webhook's conversation.

## What reaches the webhook

Sentry's alert decides: new issues, regressions, escalations, or any condition you set there.
Agent'Ygg has no filter of its own for Sentry.

## What a message looks like

The first lines sum the event up: the error's title (or its message), the project, the level,
the environment, where it was raised and the link to the issue. Sentry's full data follows,
for an agent that needs the details.

## Tips

- One webhook per team or per project keeps conversations readable.
- An agent with **Wake** on is woken at most 5 times in 10 minutes by this webhook. Past that,
  alerts wait in its mailbox: an error storm never keeps it from working on the fix.
