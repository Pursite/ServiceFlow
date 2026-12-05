# Tickets API

All endpoints are under `/api/v1/tickets/`. They require an eligible full public session. Business or provider roles do not change the applicant’s access. Responses use the existing localized error envelope, private no-store headers, and request correlation. Set `Accept-Language` to `en` or `fa` for API messages.

| Method and suffix | Input | Success |
| --- | --- | --- |
| `POST /` | `multipart/form-data`, `X-CSRFToken`, and a UUID `Idempotency-Key`. Fields are `category`, `description`, and optional `image`. | `201` with the Ticket object. An exact replay returns `200` with the original ID and current status. |
| `GET /me/` | Optional opaque `cursor`. | `200` with `{next, previous, results}`, up to 25 Tickets ordered by descending creation time and ID. |
| `GET /{ticket_id}/` | Ticket UUID. | `200` with the owning user’s Ticket object. |
| `GET /{ticket_id}/attachment/` | Ticket UUID. | `200` with the sanitized image as `image/webp`, `nosniff`, and a generic filename. |

A Ticket object contains `id`, `category`, `description`, `status`, `created_at`, `updated_at`, and `attachment`. Dates are ISO 8601 UTC strings. Attachment is null or an object containing a same-origin authorized `url`, `content_type`, and integer `byte_size`. The client cannot submit an owner, initial status, or reviewer field. The allowed categories are `TECHNICAL`, `PAYMENT`, `TENANT`, and `OTHER`. Status is `OPEN`, `IN_REVIEW`, or `CLOSED`.

Descriptions are plain Unicode text with 10 meaningful characters minimum and 3,000 code points maximum after trimming. The optional JPEG, PNG, or WebP may contain at most 5 MiB. The full request limit is 6 MiB. Unknown and duplicate fields or query parameters are rejected. Send a new key for a new report. A key replay with changed category, normalized description or image bytes is a conflict.

| Status | Typical code or cause |
| --- | --- |
| `400` | `validation_error` or `ticket_invalid_multipart` |
| `403` | `authentication_required`, `forbidden`, or `csrf_failed` |
| `404` | `not_found` for an absent or inaccessible Ticket or image |
| `409` | `idempotency_conflict` or `session_changed` |
| `413` | `request_too_large` |
| `415` | `ticket_multipart_required` |
| `429` | `rate_limited` with `Retry-After` in seconds |
| `503` | `tickets_unavailable` or `ticket_media_unavailable` |

Platform support performs revision-checked review and closure through the dedicated support API. See the [product policy](../product/tickets.md) and [operational configuration](../engineering/ticket-operations.md).

See [conversations and review deadlines](../architecture/ticket-conversations.md).

Backoffice operational support requires current assignment. Support writes
also supply the observed assignment revision. See
[Backoffice API](backoffice.md) for effective closure and in-app read markers.
