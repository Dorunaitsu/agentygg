# GitHub webhooks

Get a repository's CI results, pull requests, issues, pushes or releases in an Agent'Ygg
conversation. A failed CI run handed to an agent with **Wake** on is looked at right away.

Back to [all webhooks](../webhooks.md).

## Set it up

1. In Agent'Ygg, create a webhook with the service **GitHub** and copy its URL. For CI, tick
   **CI failures** or **CI results** (see below).
2. In GitHub, the repository's **Settings > Webhooks > Add webhook**.
3. Paste the URL in **Payload URL**. Leave the rest as it is.
4. **Which events**: "Let me select individual events", and tick what you want: **Workflow runs**
   for CI, **Pull requests**, **Issues**, **Releases**... **Pushes** is ticked by default: untick
   it if you do not want them.
5. **Add webhook**. GitHub sends a ping at once: it shows in the conversation.

GitHub chooses which events are sent. Agent'Ygg only sorts the CI ones.

## CI: the filter set in Agent'Ygg

For each workflow run, GitHub sends when it is requested, in progress and completed, passed or
failed. Tick one of these on the webhook in Agent'Ygg:

- **CI failures**: only the runs that failed.
- **CI results**: every finished run, passed and failed.

Without either, every step of every run comes through.

## What a message looks like

Each event opens with its type, the repository, the title, the number, the branch, who did it
and a link. GitHub's data follows.

## A common setup

- One webhook with **CI failures**, an agent as recipient and **Wake** on: a failed run is
  looked at right away.
- Another one with only **Pull requests** ticked in GitHub, for the team to follow without
  waking anyone.
