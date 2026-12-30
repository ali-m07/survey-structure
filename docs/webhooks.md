# Webhooks

Survey Engine signs every webhook delivery so receivers can verify the payload
came from Porsnama and has not been altered in transit.

## Request headers

| Header | Value |
| --- | --- |
| `Content-Type` | `application/json` |
| `X-Porsnama-Event-Id` | Stable UUID for the event (same across retries and replays) |
| `X-Porsnama-Timestamp` | Unix time in seconds, generated fresh for each attempt |
| `X-Porsnama-Signature-Version` | `v1` |
| `X-Survey-Signature` | Hex HMAC-SHA256 signature (legacy header name, same value) |

## Payload

```json
{
  "event": "response.completed",
  "event_id": "0b0f3d9e-2b7a-4a41-9a8e-7f6b3f0c1d2e",
  "delivery_id": 42,
  "payload_version": "v1",
  "survey_id": 7,
  "submission_id": 118,
  "answers": [{ "question_id": 12, "answer_value": 9 }]
}
```

`event` is `response.completed` for submissions and `webhook.test` for test
events sent from the Integrations console.

## Signature verification (v1)

1. Read the raw request body bytes without re-serializing them.
2. Read `X-Porsnama-Timestamp` and `X-Survey-Signature`.
3. Compute:

   ```python
   signed = timestamp.encode() + b"." + raw_body
   expected = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
   ```

4. Compare `hmac.compare_digest(expected, header_signature)`.
5. Reject timestamps older than five minutes to limit replay attacks.

The timestamp is part of the signed string, so re-serializing JSON or changing
the timestamp invalidates the signature. Retries and replays sign the same
body with a new timestamp.

## Idempotency and deduplication

Deliveries are at-least-once. Network failures can occur after your endpoint
processed a request but before Porsnama received the response, so the same
event may arrive more than once.

- Deduplicate on `X-Porsnama-Event-Id` (also in the body as `event_id`).
- Store processed event IDs for at least 24 hours before acknowledging.
- Replays triggered from the Integrations console preserve the original
  `event_id`, so a replayed event is recognised as a duplicate.
- Return a `2xx` response only after the event is durably recorded. Any other
  status is treated as a failure and may be retried.

## Retry schedule

- Success is an actual `2xx` HTTP response within the timeout (8 seconds by
  default, `WEBHOOK_TIMEOUT`).
- `408`, `429`, network errors and `5xx` responses are retried with
  exponential backoff: `min(30s * 2^(attempts-1), 1h) + jitter (0-10s)`.
- Other `4xx` responses fail immediately and are not retried.
- After `max_attempts` (default 5) the delivery becomes `dead` and can be
  replayed from the Integrations console.

## Destination URL validation

Webhook URLs must be public HTTPS endpoints. Private, loopback and link-local
addresses are rejected on create/update and re-checked before each delivery.
Local development may allow loopback HTTP while `DEBUG` is on, or list extra
hosts/IPs in the `WEBHOOK_ALLOW_PRIVATE_HOSTS` environment variable (comma
separated).

## Secret rotation

`POST /api/v1/survey/webhooks/{id}/rotate-secret/` issues a new signing secret
and returns it once. List and detail endpoints only return a masked value
(`••••` + last four characters). Update your receiver with the new secret
before rotating; deliveries signed with the old secret will fail verification.

## Console endpoints

All endpoints require authentication and are scoped to the caller's tenant and
survey access.

- `GET /api/v1/survey/surveys/{id}/webhooks/` — list webhooks with
  `masked_secret`, `event_types`, `last_success_at`, `failure_count`,
  `disabled_at`, `rotated_at`, `pending_count`, `dead_count`.
- `POST /api/v1/survey/surveys/{id}/webhooks/` — create (`url`, optional
  `event_types`); returns the raw `secret` once.
- `GET /api/v1/survey/webhooks/{id}/deliveries/?status=&page=` — paginated
  delivery timeline (20 per page).
- `POST /api/v1/survey/webhooks/{id}/deliveries/{delivery_id}/replay/` —
  reset a `failed`/`dead` delivery to `pending` while keeping `event_id`;
  returns `409` for `delivered` or `sending` deliveries.
- `POST /api/v1/survey/webhooks/{id}/test/` — send a signed `webhook.test`
  event synchronously and return the actual outcome `{status, response_status,
  error}`.
