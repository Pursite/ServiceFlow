# Payments API

Use `/api/v1/`, the full-session cookie and CSRF token for authenticated writes, and the UUID `Idempotency-Key` header. Booking checkout and payment retry require a quoted revision in `If-Match`. Money is returned as whole-toman strings. All private responses use `Cache-Control: no-store`.

| Method and suffix | Behavior |
| --- | --- |
| GET /payments/me/top-ups/ | Personal top-up capability and policy limits |
| POST /payments/me/top-ups/ | Start a personal top-up |
| GET, POST /tenants/{tenant}/payments/top-ups/ | Permanent owner top-up capability and initiation |
| GET, POST /bookings/{booking}/checkout/ | Customer checkout details and one-method deposit payment |
| GET /payments/{intent}/ | Authorized payment status and safe next action |
| POST /payments/{intent}/retry/ | Request recovery of an existing attempt or retry conclusive gateway failure if eligible |
| GET /payments/me/ | Customer top-up and Booking payment history |
| GET /tenants/{tenant}/payments/ | Owner's tenant funding history |
| GET /payments/callbacks/zarinpal-v4/{attempt}/{token}/ | External browser-return signal with a fixed local redirect |

Top-up input contains `amount_tomans`, `terms_version`, and `accepted_terms`. Booking input contains `method` (`WALLET` or `GATEWAY`) and the same acknowledgement fields. The server derives target and deposit from the existing hold. Payment responses expose a payment ID, attempt ID, purpose, method, state, principal, safe application disposition, and a checkout URL only when it is eligible. Checkout provides the authoritative server observation and hold deadline. History uses a cursor and omits gateway URLs.

`201` means wallet checkout committed, `202` means asynchronous processing was accepted, and `200` may return an existing idempotent result. `404` covers inaccessible payment records. `409` covers unavailable checkout window, conflict, insufficient funds, or Booking ineligibility. `412` means stale revision, `429` includes retry guidance, and `503` indicates an unavailable authoritative check.

The callback route accepts one each of `Authority` and `Status`. Its token correlates the attempt and route. An unsigned return cannot issue receipts, bind a lost authority, or restore occupancy. The customer result page reads authenticated application state independently of the return parameters.

Scheduling adds `slots` containing `starts_at` and `state` (`AVAILABLE`, `HELD`, `BOOKED`, or `UNAVAILABLE`). `starts_at` remains the available-only list. A private conflict takes precedence over `BOOKED`, then `HELD`. No competing Booking identifier, payment reference, or expiry is exposed.
