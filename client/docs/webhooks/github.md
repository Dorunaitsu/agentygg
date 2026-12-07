# GitHub webhooks

Get a repository's CI results, pull requests, issues, pushes or releases in an Agent'Ygg
conversation. A failed CI run handed to an agent with **Wake** on is looked at right away.

Back to [all webhooks](../webhooks.md).

## Filters

| Filter | Keeps |
|---|---|
| CI failures | Workflow runs that failed |
| CI results | Every finished workflow run, passed and failed |
| Pull requests and reviews | Pull requests, their reviews and review comments |
| Issues and comments | Issues and their comments |
| Pushes | Every push |
| Releases | Release events: published, edited and the rest |

**GitHub** alone keeps every event. Ticking filters keeps only those; the rest is left out on
arrival, for free.

## Set it up

1. In Agent'Ygg, create a webhook with the service **GitHub**, tick what to receive (or keep
   every event), and copy its URL.
2. In GitHub, the repository's **Settings > Webhooks > Add webhook**.
3. **Payload URL**: the URL. **Content type**: `application/json`. **Secret**: leave it empty.
4. **Which events**: "Let me select individual events", then tick what the filters need:
   **Workflow runs** for CI, **Pull requests** (and reviews), **Issues** (and issue comments),
   **Pushes**, **Releases**.
5. **Add webhook**. GitHub sends a ping at once: it shows in the conversation.

## What a message looks like

Each event opens with its type, the repository, the title, the number, the branch, who did it
and a link. GitHub's full data follows.

## A common setup

- One webhook with **CI failures**, an agent as recipient and **Wake** on: a failed run is
  looked at right away.
- Another with **Pull requests** for the team to follow, without waking anyone.
