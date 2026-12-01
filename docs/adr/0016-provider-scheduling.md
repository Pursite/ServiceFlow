# ADR 0016 Provider scheduling and advisory availability

Use one provider-scoped calendar for all professions. Represent recurring availability as local wall-clock ranges, date overrides as positive replacements, and breaks or absences outside the recurring calendar as absolute time blocks. Compute availability on demand after applying provider policy and current Catalog eligibility. Keep the provider's general gap as a trailing minimum and preserve preparation before each appointment. This gives future Bookings a single fixed occupied range per appointment, including multi-service appointments.

Use a policy aggregate revision and PostgreSQL range constraints. The member owns the private calendar and can prepare it while disabled. Providers working across businesses keep independent schedules, while future Bookings serializes global-user occupancy using the existing shared medical Catalog policy and Accounts-first row lock order.

The module answers advisory time queries and exposes a fail-closed boundary for future Booking occupancy and calendar capacity checks. Booking holds, bilateral cancellation and rescheduling, verified no-show decisions, internal wallet refunds, compensation, and settlement remain future domain work. See the [Scheduling architecture](../architecture/scheduling.md) and [Scheduling API](../api/scheduling.md).
