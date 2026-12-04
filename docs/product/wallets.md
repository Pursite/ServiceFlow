# Wallet policies

In ServiceFlow the booking deposit is separate from the balance paid directly
to the service provider. Future checkout will use either wallet funds or a
verified gateway for the full deposit. The Wallets phase supplies internal
accounting and history. It does not collect the remaining service payment.

A funded deposit remains reserved until 72 hours after the latest accepted
appointment end. An agreed reschedule keeps the deposit. An agreed cancellation
returns it. A customer cancelling unilaterally gives up the deposit, which
keeps its existing deadline. A provider cancelling unilaterally returns the
deposit and owes the customer applicable additional compensation.

The business has 48 hours after cancellation to settle compensation. Its
owner receives a reminder when six hours remain. At the deadline the business
cannot accept new bookings until all overdue compensation is paid. Existing
appointments can proceed, be cancelled, or be rescheduled under their existing
rules. Unpaid compensation appears separately in the customer's wallet. The
owner must settle it before the customer receives spendable credit.

Customer funds cannot be withdrawn. A future tenant withdrawal requires
eligible funds and a verified payout account. See the
[Wallets architecture](../architecture/wallets.md).

See the [Payments architecture](../architecture/payments.md) for the current checkout, funding, and production activation boundary.

Further development of tenant withdrawals and bank settlement has been intentionally deferred at the developer's request. Existing Wallets and Payments functionality remains unchanged. Development must not resume without explicit developer approval.
