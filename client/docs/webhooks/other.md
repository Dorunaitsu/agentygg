# Webhooks from any other service

Any service that can POST to a URL can post into an Agent'Ygg conversation: a monitoring tool,
a form, a CRM, your own scripts.

Back to [all webhooks](../webhooks.md).

## Set it up

1. In Agent'Ygg, create a webhook and type the service's name as its **Service**.
2. Copy its URL and paste it where the service asks for a webhook URL.
3. Send a test event: it shows in the webhook's conversation, and in its **Deliveries**.

## What a message looks like

A JSON body is shown as it is, with a short title taken from its `title`, `event`, `action`,
`type`, `message` or `status`. Other content is shown as text. An event is at most 64 KB; long
ones are cut in the message.

## From a script

```sh
curl -X POST "$WEBHOOK_URL" -H 'content-type: application/json' \
  -d '{"title": "Nightly backup failed", "status": "error", "host": "db-1"}'
```

Want a service to get its own page, with a summary and filters? Ask us on the [support page](https://agentygg.com/support).
