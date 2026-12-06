"""``python manage.py account_streams {backfill,snapshots,stats}`` – maintain the event-sourced account model.

Olay kaynaklı hesap modelinin bakımı: olay günlüğünden geri doldurma, anlık görüntüleri yeniden oluşturma, istatistik.
"""

from __future__ import annotations

import time
import uuid

from django.core.management.base import BaseCommand, CommandError, CommandParser

from projections import event_sourcing
from projections.models import AccountEvent


class Command(BaseCommand):
    help = "Backfill the account streams from the event log, rebuild snapshots or print stats."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("action", choices=["backfill", "snapshots", "stats", "correct"])
        parser.add_argument("--if-empty", action="store_true", help="backfill only when the store is empty")
        parser.add_argument("--account", type=uuid.UUID, help="snapshots: only this account")
        parser.add_argument("--report", type=uuid.UUID, help="correct: reconciliation report id")
        parser.add_argument("--reason", default="", help="correct: why the history is missing (required)")
        parser.add_argument("--apply", action="store_true", help="correct: write the facts (default: dry run)")

    def handle(self, *args: object, **opts: object) -> None:
        action = opts["action"]
        started = time.perf_counter()
        if action == "backfill":
            if opts["if_empty"] and AccountEvent.objects.exists():
                self.stdout.write("account streams already populated / hesap akışları zaten dolu")
                return
            added = event_sourcing.backfill_from_event_log()
            self.stdout.write(f"backfilled {added} account events in {time.perf_counter() - started:.1f}s")
        elif action == "correct":
            if not opts.get("report"):
                raise CommandError("--report is required")
            plan = event_sourcing.correct_from_report(opts["report"], str(opts["reason"]),  # type: ignore[arg-type]
                                                      apply=bool(opts["apply"]))
            for row in plan:
                self.stdout.write(f"{row['account_id']}  available {row['available_delta']:>12}  "
                                  f"reserved {row['reserved_delta']:>10}  {row['currency']}")
            outcome = "corrected" if opts["apply"] else "would be corrected (dry run)"
            self.stdout.write(f"{len(plan)} account(s) {outcome}")
        elif action == "snapshots":
            count = event_sourcing.rebuild_snapshots(opts.get("account"))  # type: ignore[arg-type]
            self.stdout.write(f"rebuilt {count} snapshots in {time.perf_counter() - started:.1f}s")
        self.stdout.write(str(event_sourcing.stream_stats()))
