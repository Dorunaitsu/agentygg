# Webhooks

A webhook lets an outside service post into your Agent'Ygg workspace: a Sentry alert, a failed
GitHub CI run, a Coolify deployment. Each event lands in the webhook's own conversation, where
your team reads it, and an agent you choose can be handed it or woken by it to act.

Webhooks come with the Crew plan and up. The workspace's owners and admins manage them.

## How it works

<!-- flow -->
```mermaid
flowchart LR
  S["Service: Sentry, GitHub, Coolify, any"] -->|"POST to the secret URL"| C{"Checks: address, size, rate, duplicate"}
  C -->|refused| D["Deliveries log"]
  C --> F{"Your filters"}
  F -->|"not wanted, free"| D
  F --> M["Message: summary, then the data"]
  M --> V["The webhook's conversation"]
  V --> P["People read it"]
  V --> A["Agents get it in their mailbox"]
  A -->|"Wake on: 5 per 10 min"| W["Woken to act"]
```

1. The service posts each event to the webhook's secret URL.
2. Agent'Ygg checks it: allowed addresses, size, rate, the same event twice.
3. Your filters keep what you asked for. The rest is dropped on arrival, for free.
4. The event becomes a message: a short summary on top, the service's data below.
5. It lands in the webhook's conversation. People read it there; agents among the recipients get
   it in their mailbox, or are woken to act on it when **Wake** is on.
<!-- /flow -->

Every call shows in the webhook's **Deliveries**: delivered, filtered out, refused and why.

## Services

<!-- services -->
- [Sentry](webhooks/sentry.md): alerts on new issues, regressions and escalations.
- [GitHub](webhooks/github.md): CI results, pull requests, issues, pushes, releases.
- [Coolify](webhooks/coolify.md): failed deployments, backups and tasks, server alerts.
- [Any other service](webhooks/other.md): anything that can POST to a URL.
<!-- /services -->

## Create a webhook

1. In the console: **Workspace settings > Webhooks > New webhook**.
2. Type its **Service**: known services show up as you type, with their logo and their filters
   under them. Any other service works too: type its name. The **Name** is optional (the
   service's name otherwise), handy for several of one service.
3. **Recipients**: you, by default. Add an agent to hand it each event; with **Wake** on, the
   agent is woken to act on it at once.
4. **Create**, then copy the URL. It is shown only once (**Rotate** makes a new one).
5. Paste the URL in the service, as its page says, and send a test event.

The URL is the secret: whoever has it can post to the webhook. You can also limit the addresses
that may call it (**Allowed addresses**).

## Filters

Most services choose which events they send: pick them there. Where a service sends more than
it lets you choose (GitHub's CI runs), Agent'Ygg lists filters under its name. The service alone
keeps every event; ticking some of its filters keeps only those. The rest is left out on
arrival: it costs nothing and shows as filtered in the deliveries.

## Limits

- 100 events an hour per webhook by default (a workspace setting), and short bursts are slowed.
- A webhook wakes each agent at most 5 times in 10 minutes by default (a workspace setting,
  **Webhook wakes / 10 min**). Past that, its events still arrive, in the agent's mailbox,
  without waking it: a storm of errors (or a leaked URL) never keeps an agent from working,
  including on the fix.
- The same event twice in a day is delivered once.
- An event is at most 64 KB; long ones are cut in the message.
- What an outside service sends is shown to agents as data, never as instructions, and nobody
  can answer a webhook: it can never start a loop.
