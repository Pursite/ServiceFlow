import json

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

CHECKS = {
    "verified_without_disposition": """
        SELECT count(*) FROM payments_paymentreceipt r
        LEFT JOIN payments_paymentapplication a ON a.receipt_id = r.id
        WHERE a.receipt_id IS NULL
    """,
    "open_cases": "SELECT count(*) FROM payments_reconciliationcase WHERE resolved_at IS NULL",
    "unresolved_gateway_attempts": """
        SELECT count(*) FROM payments_paymentattempt
        WHERE method = 'GATEWAY' AND state IN ('INITIATING', 'UNKNOWN', 'AWAITING_VERIFICATION')
    """,
    "financial_link_mismatch": """
        SELECT count(*) FROM payments_paymentapplication a
        JOIN payments_paymentreceipt r ON r.id = a.receipt_id
        JOIN payments_paymentattempt p ON p.id = r.attempt_id
        JOIN payments_paymentintent i ON i.id = p.intent_id
        LEFT JOIN wallets_walletoperation o ON o.id = a.operation_id
        LEFT JOIN wallets_fundingevidence f ON f.reference = o.evidence_id
        LEFT JOIN wallets_journalentry j ON j.operation_id = o.id
        LEFT JOIN bookings_bookingevent b ON b.id = a.booking_event_id
        WHERE f.reference IS DISTINCT FROM r.id OR a.intent_id <> i.id
          OR f.amount_tomans <> i.amount_tomans OR o.amount_tomans <> r.principal_tomans
          OR j.sealed_at IS NULL OR b.id IS DISTINCT FROM o.booking_event_id
          OR (b.id IS NOT NULL AND (b.booking_id <> i.booking_id OR b.receipt_reference <> r.id))
    """,
}


class Command(BaseCommand):
    help = "Report payment evidence and ledger discrepancies without updating financial history."

    def handle(self, *args, **options):
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            cursor.execute("SET LOCAL statement_timeout = '20s'")
            results = {}
            for name, query in CHECKS.items():
                cursor.execute(query)
                results[name] = cursor.fetchone()[0]
        self.stdout.write(json.dumps(results, sort_keys=True))
        if any(results.values()):
            raise CommandError(
                "Unresolved Payments work or financial discrepancies require review."
            )
