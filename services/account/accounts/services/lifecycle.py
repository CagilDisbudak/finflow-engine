"""Account lifecycle: opening, visibility rules, freeze / unfreeze / close, beneficiary lookup.

Hesap yaşam döngüsü: açılış, görünürlük kuralları, dondurma / çözme / kapatma, alıcı sorgulama.

Every state change writes the domain event (``account.created`` / ``account.status_changed``) **and** an
``audit.recorded`` event to the outbox in the same transaction as the row change.
Her durum değişikliği, satır değişikliği ile aynı işlemde alan olayını ve denetim olayını outbox'a yazar.
"""

from __future__ import annotations

import re
import uuid
from decimal import Decimal

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import QuerySet
from django.utils import timezone
from finflow_common.audit import audit_event
from finflow_common.auth.principal import Principal
from finflow_common.errors import ApiError, ErrorCode, NotFound, PermissionDenied
from finflow_common.events import new_event
from finflow_common.events.schemas import AccountCreated, AccountStatusChanged, Role
from finflow_common.logging import get_logger
from finflow_common.money import format_amount, parse_amount
from finflow_common.outbox.django_app.services import add_to_outbox

from accounts import account_numbers
from accounts.account_numbers import generate_account_number
from accounts.models import Account
from accounts.services.common import SERVICE

log = get_logger(__name__)

MAX_NUMBER_ATTEMPTS = 8

#: action → (allowed source statuses, target status, roles allowed to perform it)
TRANSITIONS: dict[str, tuple[frozenset[str], str, frozenset[Role]]] = {
    "freeze": (frozenset({Account.Status.ACTIVE}), Account.Status.FROZEN, frozenset({Role.OPERATOR, Role.ADMIN})),
    "unfreeze": (frozenset({Account.Status.FROZEN}), Account.Status.ACTIVE, frozenset({Role.OPERATOR, Role.ADMIN})),
    "close": (
        frozenset({Account.Status.ACTIVE, Account.Status.FROZEN}),
        Account.Status.CLOSED,
        frozenset({Role.CUSTOMER, Role.OPERATOR, Role.ADMIN}),
    ),
}


# --------------------------------------------------------------------------------------- visibility
def visible_accounts(principal: Principal) -> QuerySet[Account]:
    """Object-level rule: customers see only their own accounts, staff roles see every account.

    Nesne düzeyi kural: müşteri yalnızca kendi hesaplarını, personel tüm hesapları görür.
    """
    queryset = Account.objects.all()
    if principal.is_customer:
        return queryset.filter(customer_id=principal.user_id)
    if principal.is_staff:
        return queryset
    return queryset.none()  # pragma: no cover - every Role is either customer or staff


def get_visible_account(principal: Principal, account_id: uuid.UUID, *, for_update: bool = False) -> Account:
    """Return the account or raise 404 (no existence leak for other customers' accounts).

    Hesabı döndürür; başkasının hesabı için 404 (varlık bilgisi sızdırılmaz).
    """
    queryset = visible_accounts(principal)
    if for_update:
        queryset = queryset.select_for_update()
    account = queryset.filter(pk=account_id).first()
    if account is None:
        raise NotFound("Account")
    return account


# ------------------------------------------------------------------------------------------ opening
def overdraft_limit_for(account_type: str) -> Decimal:
    """Overdraft policy: configured per type, only CHECKING may overdraw. / Kredili limit politikası."""
    if account_type != Account.Type.CHECKING:
        return Decimal("0")
    raw = settings.OVERDRAFT_LIMITS.get(account_type, "0")
    return parse_amount(raw, allow_zero=True)


def initials_from_email(email: str | None) -> str:
    """Holder initials for beneficiary lookups, derived from the token e-mail (``alice.doe@…`` → ``A.D.``).

    Alıcı sorgulaması için baş harfler (token e-postasından türetilir). The account service does not own
    customer names (identity does), so this is the only privacy-preserving hint available.
    """
    if not email or "@" not in email:
        return ""
    local = email.split("@", 1)[0]
    parts = [p for p in re.split(r"[._+\-]+", local) if p and p[0].isalpha()]
    return "".join(f"{p[0].upper()}." for p in parts[:3])


def _is_account_number_collision(exc: IntegrityError) -> bool:
    constraint = getattr(getattr(exc.__cause__, "diag", None), "constraint_name", None) or str(exc)
    return "account_number" in constraint


def _insert_account(**fields: object) -> Account:
    """Insert with a fresh random number; retry on the (astronomically rare) collision.

    Rastgele numara ile ekler; (son derece nadir) çakışmada yeniden dener. Each attempt runs in a savepoint
    so a collision does not abort the surrounding transaction.
    """
    for attempt in range(1, MAX_NUMBER_ATTEMPTS + 1):
        number = generate_account_number()
        try:
            with transaction.atomic():
                return Account.objects.create(account_number=number, **fields)
        except IntegrityError as exc:
            if not _is_account_number_collision(exc):
                raise
            log.warning("account_number_collision", attempt=attempt)
    raise ApiError(ErrorCode.CONFLICT, "Could not allocate a unique account number, please retry")


def create_account(principal: Principal, *, account_type: str, currency: str, nickname: str = "",
                   tenant: str | None = None, ip: str | None = None) -> Account:
    """Open an account for the authenticated customer. / Kimliği doğrulanmış müşteri için hesap açar."""
    if not principal.is_customer:
        raise PermissionDenied("Only customers can open accounts")
    with transaction.atomic():
        account = _insert_account(
            customer_id=principal.user_id,
            account_type=account_type,
            currency=currency,
            nickname=nickname or "",
            holder_initials=initials_from_email(principal.email),
            overdraft_limit=overdraft_limit_for(account_type),
            tenant=tenant or settings.TENANTS[0],
        )
        add_to_outbox(new_event(
            "account.created",
            AccountCreated(
                account_id=account.id, customer_id=account.customer_id, account_number=account.account_number,
                account_type=account.account_type, currency=account.currency,
                overdraft_limit=account.overdraft_limit, status=account.status, created_at=account.created_at,
                tenant=account.tenant,
            ),
            producer=SERVICE,
            key=str(account.id),
        ))
        add_to_outbox(audit_event(
            service=SERVICE, action="account.create", resource_type="account", resource_id=account.id,
            principal=principal, ip=ip,
            details={"account_type": account.account_type, "currency": account.currency,
                     "account_number": account.account_number},
        ))
    log.info("account_created", account_id=str(account.id), account_type=account.account_type)
    return account


# ----------------------------------------------------------------------------------- status changes
def change_status(principal: Principal, account_id: uuid.UUID, action: str, *, reason: str | None = None,
                  ip: str | None = None) -> Account:
    """Freeze, unfreeze or close an account under a row lock. / Hesabı satır kilidi altında dondurur/çözer/kapatır.

    Closing requires both balances to be exactly zero (no money, no open reservations, no overdraft debt);
    the lock guarantees no reservation or credit can slip in between the check and the update.
    Kapatma için iki bakiye de tam sıfır olmalıdır; kilit, kontrol ile güncelleme arasına işlem girmesini engeller.
    """
    allowed_from, target, roles = TRANSITIONS[action]
    if principal.role not in roles:
        raise PermissionDenied()
    with transaction.atomic():
        account = get_visible_account(principal, account_id, for_update=True)
        if account.status not in allowed_from:
            raise ApiError(ErrorCode.INVALID_STATE_TRANSITION,
                           f"Cannot {action} an account with status {account.status}",
                           details={"status": account.status})
        if action == "close":
            if principal.is_customer and account.status == Account.Status.FROZEN:
                raise ApiError(ErrorCode.ACCOUNT_NOT_ACTIVE, "A frozen account can only be closed by staff")
            if account.available_balance != 0 or account.reserved_balance != 0:
                raise ApiError(
                    ErrorCode.BUSINESS_RULE_VIOLATION,
                    "An account can only be closed when its available and reserved balances are both zero",
                    details={"available_balance": format_amount(account.available_balance),
                             "reserved_balance": format_amount(account.reserved_balance)},
                )
        from_status = account.status
        now = timezone.now()
        account.status = target
        account.version += 1
        update_fields = ["status", "version", "updated_at"]
        if target == Account.Status.CLOSED:
            account.closed_at = now
            update_fields.append("closed_at")
        account.save(update_fields=update_fields)

        add_to_outbox(new_event(
            "account.status_changed",
            AccountStatusChanged(
                account_id=account.id, customer_id=account.customer_id, from_status=from_status,
                to_status=target, reason=reason or None, changed_by=principal.user_id, changed_at=now,
            ),
            producer=SERVICE,
            key=str(account.id),
        ))
        add_to_outbox(audit_event(
            service=SERVICE, action=f"account.{action}", resource_type="account", resource_id=account.id,
            principal=principal, ip=ip,
            details={"from_status": from_status, "to_status": target, "reason": reason or None},
        ))
    log.info("account_status_changed", account_id=str(account.id), from_status=from_status, to_status=target)
    return account


# -------------------------------------------------------------------------------------------- lookup
def lookup_by_number(raw_number: str) -> Account:
    """Resolve a beneficiary by account number (with or without spaces). / Hesap numarasıyla alıcı bulur."""
    number = account_numbers.normalize(raw_number)
    if not account_numbers.is_valid(number):
        raise ApiError(ErrorCode.VALIDATION_ERROR, "Invalid account number",
                       details={"errors": {"account_number": ["Invalid format or check digits"]}})
    account = Account.objects.filter(account_number=number).first()
    if account is None:
        raise NotFound("Account")
    return account
