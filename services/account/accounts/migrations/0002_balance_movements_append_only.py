"""Make ``balance_movements`` append-only at the database level.

``balance_movements`` tablosunu veritabanı düzeyinde yalnızca eklemeli (append-only) yapar.

A ``BEFORE UPDATE OR DELETE`` row trigger raises an exception, so not even a raw SQL statement or a buggy
migration can rewrite the history of balance changes. (TRUNCATE is an administrative operation and stays
possible – test isolation relies on it.)
``BEFORE UPDATE OR DELETE`` tetikleyicisi istisna fırlatır; ham SQL bile bakiye geçmişini değiştiremez.
"""

from django.db import migrations

FORWARD = """
CREATE OR REPLACE FUNCTION forbid_balance_movement_mutation() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'balance_movements is append-only: % is not allowed', TG_OP
        USING ERRCODE = 'integrity_constraint_violation',
              HINT = 'Record a new compensating movement instead / Yeni bir telafi hareketi ekleyin';
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER balance_movements_append_only
    BEFORE UPDATE OR DELETE ON balance_movements
    FOR EACH ROW EXECUTE FUNCTION forbid_balance_movement_mutation();
"""

BACKWARD = """
DROP TRIGGER IF EXISTS balance_movements_append_only ON balance_movements;
DROP FUNCTION IF EXISTS forbid_balance_movement_mutation();
"""


class Migration(migrations.Migration):
    dependencies = [("accounts", "0001_initial")]

    operations = [migrations.RunSQL(FORWARD, BACKWARD)]
