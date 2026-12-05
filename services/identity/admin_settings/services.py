"""Admin settings application service. / Yönetici ayarları uygulama servisi."""

from __future__ import annotations

from typing import Any

from django.db import transaction
from finflow_common.auth.principal import Principal

from admin_settings.models import AdminSetting
from audit.services import emit_audit


def upsert_setting(admin: Principal, key: str, value: Any, description: str | None, *,
                   ip: str | None) -> tuple[AdminSetting, bool]:
    """Create or replace a setting and audit the change in the same transaction.

    Ayarı oluşturur veya değiştirir; değişiklik aynı işlemde denetlenir (değerler maskelenir).
    """
    with transaction.atomic():
        setting = AdminSetting.objects.select_for_update().filter(key=key).first()
        created = setting is None
        previous = None if created else setting.value
        if setting is None:
            setting = AdminSetting(key=key, value=value, description=description or "", updated_by=admin.user_id)
        else:
            setting.value = value
            if description is not None:
                setting.description = description
            setting.updated_by = admin.user_id
        setting.full_clean()
        setting.save()
        emit_audit(action="settings.update", resource_type="admin_setting", resource_id=key, actor=admin,
                   details={"key": key, "created": created, "previous_value": previous, "new_value": value}, ip=ip)
    return setting, created
