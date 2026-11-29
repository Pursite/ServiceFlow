# Private owner details API

`GET /api/v1/account/me/owner-identity/` requires a full public session and an active ownership in a nonarchived tenant. It returns account first and last name, masked national ID or null, status, revision, review/submission timestamps, controlled reason code, and whether collection is enabled. Revision zero signals there is no submission.

`PUT` on the same route requires CSRF and the quoted `If-Match` revision. Send `first_name`, `last_name`, and `national_id` as strings. The national ID accepts ASCII, Persian, and Arabic digits, preserves leading zeros, validates the checksum, and rejects repeated-digit placeholders. The response is the same masked representation. A missing revision returns 428, stale revision returns 412, and disabled collection or unavailable keys return 503. Responses are private and noncacheable.

A dedicated Django Admin review view allows explicitly authorized staff to inspect masked details and approve or reject the current revision. Approval is manual review of the submitted details. It conveys no official government verification.
