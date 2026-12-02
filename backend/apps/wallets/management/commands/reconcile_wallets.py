import json

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

CHECKS = {
    "account_balance": """
        SELECT count(*) FROM (
            SELECT a.id FROM wallets_ledgeraccount a
            LEFT JOIN wallets_ledgerposting p ON p.account_id = a.id
            GROUP BY a.id, a.balance, a.kind
            HAVING a.balance::numeric <> coalesce(sum(CASE
                WHEN (p.side = 'D') = (a.kind IN ('CLEARING', 'RECEIVABLE'))
                THEN p.amount_tomans ELSE -p.amount_tomans END), 0)
        ) failures
    """,
    "journal_balance": """
        SELECT count(*) FROM (
            SELECT j.operation_id FROM wallets_journalentry j
            LEFT JOIN wallets_ledgerposting p ON p.journal_id = j.operation_id
            GROUP BY j.operation_id, j.sealed_at
            HAVING j.sealed_at IS NULL OR count(p.id) < 2
              OR sum(CASE WHEN p.side = 'D' THEN p.amount_tomans ELSE -p.amount_tomans END) <> 0
        ) failures
    """,
    "reserved_balance": """
        SELECT count(*) FROM wallets_ledgeraccount a
        WHERE a.kind = 'TENANT_RESERVED' AND a.balance <> coalesce((
            SELECT sum(o.amount_tomans) FROM wallets_depositreservation r
            JOIN wallets_walletoperation o ON o.id = r.origin_id
            WHERE r.state = 'RESERVED' AND o.wallet_id = a.wallet_id
        ), 0)
    """,
    "unsettled_balance": """
        SELECT count(*) FROM wallets_ledgeraccount a
        JOIN wallets_wallet w ON w.id = a.wallet_id
        WHERE a.kind IN ('PAYABLE', 'RECEIVABLE') AND a.balance <> coalesce((
            SELECT sum(o.amount_tomans) FROM wallets_compensationobligation o
            WHERE o.settled_at IS NULL AND (o.tenant_id = w.tenant_id OR o.customer_id = w.user_id)
        ), 0)
    """,
    "historical_rounding_differences": """
        SELECT count(*) FROM wallets_walletoperation WHERE historical_difference
    """,
    "unmatched_evidence": """
        SELECT count(*) FROM wallets_fundingevidence e WHERE NOT EXISTS (
            SELECT FROM wallets_walletoperation o WHERE o.evidence_id = e.reference
        )
    """,
}


class Command(BaseCommand):
    help = "Compare authoritative ledger totals and Wallets state without modifying records."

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
                "Wallet reconciliation found discrepancies. Review source evidence and the ledger."
            )
