"""Make ``audit_logs`` append-only at the database level.

``audit_logs`` tablosunu veritabanı düzeyinde yalnızca eklemeli yapar.

Security: a ``BEFORE UPDATE OR DELETE`` row trigger raises for every attempt, whatever the client (ORM, raw
SQL, psql). Only a schema owner can drop the trigger, which is itself a visible DDL change.
Güvenlik: istemci ne olursa olsun her UPDATE/DELETE girişimi tetikleyici tarafından reddedilir.
"""

from django.db import migrations

FORWARD = """
CREATE OR REPLACE FUNCTION audit_logs_forbid_mutation() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_logs is append-only: % is not allowed', TG_OP
        USING ERRCODE = 'restrict_violation';
END;
$$;

CREATE TRIGGER trg_audit_logs_append_only
    BEFORE UPDATE OR DELETE ON audit_logs
    FOR EACH ROW EXECUTE FUNCTION audit_logs_forbid_mutation();
"""

BACKWARD = """
DROP TRIGGER IF EXISTS trg_audit_logs_append_only ON audit_logs;
DROP FUNCTION IF EXISTS audit_logs_forbid_mutation();
"""


class Migration(migrations.Migration):
    dependencies = [("audit", "0001_initial")]

    operations = [migrations.RunSQL(FORWARD, BACKWARD)]
