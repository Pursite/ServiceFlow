# Backoffice product scope

The owner can inspect platform operations, tickets, support activity and
read-only financial records. The owner can moderate businesses, review owner
identity and payout accounts through existing domain rules, manage support
grants and availability, and review or reassign tickets. A restored business
returns to DRAFT. Customer management is inspection-only, and existing Booking
recovery stays in Django Admin.

Support personnel work on assigned tickets. They can reply, begin review,
extend the current response deadline, close, and investigate active cases.
At effective closure their recorded assignment allows reading the conversation.
Protected original attachments and investigation access end at that boundary.
Support can inspect their own authored history.

Ticket updates use in-app unread indicators. An acknowledgment covers status
shown and a contiguous prefix of actually displayed replies, with older pages
needed if they precede the currently acknowledged position. Tickets generate
no email or SMS. Security authentication email continues under Accounts.

Staff performance follows authored replies and actual closure events.
Assignment workload has its own metric. Financial workspaces display
provenance and balances with no new financial mutation authority. Withdrawal
and bank settlement development remains deferred at the developer's request.

The owner signs in with the configured Django Admin Account's existing
username and password. Management sessions remain independent, and
sensitive operations require password confirmation. Support continues to
use email OTP elevation.
