# Payment provider integration

Payments owns domain-specific gateway contracts and receipts. See the [Payments architecture](payments.md) and [ZarinPal REST v4 adapter guide](../engineering/zarinpal-adapter.md) for the implemented contract and its verified capabilities. [Payment operations](../engineering/payment-operations.md) describes the database roles, historical profiles and recovery procedures.

Production activation, gateway timing approval for direct Booking checkout, merchant verification and bank settlement require separate authorization.
