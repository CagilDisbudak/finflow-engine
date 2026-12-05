"""Idempotently create the demo staff accounts. / Demo personel hesaplarını idempotent olarak oluşturur.

Password comes from ``DEMO_USER_PASSWORD`` only (never hard-coded); the command refuses to run without it.
Parola yalnızca ``DEMO_USER_PASSWORD`` ortam değişkeninden gelir; tanımlı değilse komut çalışmaz.
Existing accounts are left untouched unless ``--reset-password`` is given.
"""

from __future__ import annotations

import os
from typing import Any

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction

from audit.services import emit_audit
from users.models import User, UserRole

STAFF_ACCOUNTS: tuple[tuple[str, str, str, str], ...] = (
    ("admin@finflow.local", UserRole.ADMIN, "Ada", "Admin"),
    ("operator@finflow.local", UserRole.OPERATOR, "Oscar", "Operator"),
    ("analyst@finflow.local", UserRole.FRAUD_ANALYST, "Ayla", "Analyst"),
    ("auditor@finflow.local", UserRole.AUDITOR, "Umut", "Auditor"),
)


class Command(BaseCommand):
    help = "Create demo staff users (admin, operator, analyst, auditor) from DEMO_USER_PASSWORD."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--reset-password", action="store_true",
                            help="Also reset the password of already existing demo staff accounts.")

    def handle(self, *args: Any, **options: Any) -> None:
        password = os.getenv("DEMO_USER_PASSWORD", "")
        if not password:
            raise CommandError("DEMO_USER_PASSWORD is not set; refusing to create demo staff accounts.")
        try:
            validate_password(password)
        except ValidationError as exc:
            raise CommandError("DEMO_USER_PASSWORD violates the password policy: " + " ".join(exc.messages)) from exc

        created = updated = 0
        for email, role, first_name, last_name in STAFF_ACCOUNTS:
            with transaction.atomic():
                user = User.objects.select_for_update().filter(email=email).first()
                if user is None:
                    user = User.objects.create_user(email=email, password=password, first_name=first_name,
                                                    last_name=last_name, role=role)
                    emit_audit(action="user.create", resource_type="user", resource_id=user.id,
                               details={"email": email, "role": role, "source": "seed_staff"})
                    created += 1
                    self.stdout.write(f"created {email} ({role})")
                elif options["reset_password"]:
                    user.set_password(password)
                    user.failed_login_count = 0
                    user.locked_until = None
                    user.save(update_fields=["password", "failed_login_count", "locked_until", "updated_at"])
                    emit_audit(action="user.password_reset", resource_type="user", resource_id=user.id,
                               details={"email": email, "source": "seed_staff"})
                    updated += 1
                    self.stdout.write(f"password reset for {email}")
                else:
                    self.stdout.write(f"exists  {email} ({user.role}) – unchanged")
        self.stdout.write(self.style.SUCCESS(f"seed_staff done: {created} created, {updated} updated"))
