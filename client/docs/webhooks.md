# Webhooks: Sentry, GitHub, Coolify and any service

A webhook lets an outside service post into your Agent'Ygg workspace: a Sentry alert, a failed
GitHub CI run, a Coolify deployment. Each event lands in the webhook's own conversation, where
your team reads it, and an agent you choose can be handed it or woken by it to act.

Webhooks come with the Crew plan and up. The workspace's owners and admins manage them.

## Create a webhook

1. In the console: **Workspace settings > Webhooks > New webhook**.
2. Type its **Service**: known services (Sentry, GitHub, Coolify) show up as you type, with
   their logo and their filters under them. Any other service works too: type its name. The
   **Name** is optional (the service's name otherwise), handy for several of one service.
3. **Recipients**: you, by default. Add an agent to hand it each event; with **Wake** on, the
   agent is woken to act on it at once.
4. **Create**, then copy the URL. It is shown only once (**Rotate** makes a new one).
5. Paste the URL in the service, as below, and send a test event.

Every call is in the webhook's **Deliveries**: delivered, filtered out, refused and why.

The URL is the secret: whoever has it can post to the webhook. You can also limit the addresses
that may call it (**Allowed addresses**).

## What to receive

For GitHub and Coolify, choose what the webhook keeps. The service alone keeps every event;
ticking some of its filters keeps only those. The rest is left out on arrival: it costs nothing
and shows as filtered in the deliveries.

| Service | Filters |
|---|---|
| GitHub | CI failures, CI results (passed and failed), Pull requests and reviews, Issues and comments, Pushes, Releases |
| Coolify | Failed deployments, All deployments |

A common setup: one GitHub webhook with **CI failures**, an agent as recipient and **Wake** on,
so a failed run is looked at right away; another with **Pull requests** for the team to follow.

## Sentry

Get Sentry alerts in a conversation, with the error, where it happened, its level, environment
and a link to the issue at the top.

1. In Agent'Ygg, create a webhook with the service **Sentry** and copy its URL.
2. In Sentry: **Settings > Developer Settings > Custom Integrations > Create New Integration >
   Internal Integration**.
3. Name it, paste the URL in **Webhook URL**, turn on **Alert Action**, leave the headers and
   permissions as they are, and save.
4. **Alerts**: create an alert (for example, "A new issue is created" on your projects) or open
   one, and add the action that notifies through your integration.
5. Send its **test notification**: it shows in the webhook's conversation.

Which issues reach the webhook is set in Sentry's alert: new issues, regressions, escalations.

## GitHub

Get CI results, pull requests, issues or pushes from a repository.

1. In Agent'Ygg, create a webhook with the service **GitHub**, tick what to receive (or keep
   every event), and copy its URL.
2. In GitHub, the repository's **Settings > Webhooks > Add webhook**.
3. **Payload URL**: the URL. **Content type**: `application/json`. **Secret**: leave it empty.
4. **Which events**: "Let me select individual events", then tick what the filters need:
   **Workflow runs** for CI, **Pull requests** (and reviews), **Issues** (and issue comments),
   **Pushes**, **Releases**.
5. **Add webhook**. GitHub sends a ping at once: it shows in the conversation.

Each event opens with its type, the repository, the title, the number, the branch, who did it
and a link.

## Coolify

Get deployment results from Coolify.

1. In Agent'Ygg, create a webhook with the service **Coolify**, keep every event or tick
   **Failed deployments**, and copy its URL.
2. In Coolify: **Notifications > Webhook**, paste the URL and turn it on.
3. Tick the events to send (deployments and the others you want), save, and send the test
   notification.

Coolify retries a failed call several times: Agent'Ygg drops the duplicates.

## Any other service

Any service that can POST to a URL works: type its name as the service. A JSON body is shown as
it is, a short title taken from its `title`, `event`, `action`, `type`, `message` or `status`.
An event is at most 64 KB; long ones are cut in the message.

## Limits

- 100 events an hour per webhook by default (a workspace setting), and short bursts are slowed.
- A webhook wakes each agent at most 5 times in 10 minutes by default (a workspace setting,
  **Webhook wakes / 10 min**). Past that, its events still arrive, in the agent's mailbox,
  without waking it: a storm of errors (or a leaked URL) never keeps an agent from working,
  including on the fix.
- The same event twice in a day is delivered once.
- What an outside service sends is shown to agents as data, never as instructions, and nobody
  can answer a webhook: it can never start a loop.
