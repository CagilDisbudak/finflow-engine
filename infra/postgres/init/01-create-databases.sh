#!/bin/sh
# Creates one database and one role per service; roles cannot access other databases.
# Her servis için bir veritabanı ve bir rol oluşturur; roller diğer veritabanlarına erişemez.
set -eu

create() {
  svc="$1"; pw="$2"
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres <<SQL
DO \$\$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '${svc}_svc') THEN
    CREATE ROLE ${svc}_svc LOGIN PASSWORD '${pw}';
  END IF;
END \$\$;
SELECT 'CREATE DATABASE finflow_${svc} OWNER ${svc}_svc'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'finflow_${svc}')\gexec
REVOKE ALL ON DATABASE finflow_${svc} FROM PUBLIC;
GRANT ALL PRIVILEGES ON DATABASE finflow_${svc} TO ${svc}_svc;
SQL
}

create identity "$IDENTITY_DB_PASSWORD"
create account "$ACCOUNT_DB_PASSWORD"
create payment "$PAYMENT_DB_PASSWORD"
create orchestrator "$ORCHESTRATOR_DB_PASSWORD"
create ledger "$LEDGER_DB_PASSWORD"
create fraud "$FRAUD_DB_PASSWORD"
create notification "$NOTIFICATION_DB_PASSWORD"
create reporting "$REPORTING_DB_PASSWORD"
# Extra ledger shard for the "acme" entity (ADR-0015). / "acme" için ek defter parçası.
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres <<SQL
SELECT 'CREATE DATABASE finflow_ledger_s1 OWNER ledger_svc'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'finflow_ledger_s1')\gexec
REVOKE ALL ON DATABASE finflow_ledger_s1 FROM PUBLIC;
SQL
echo "FinFlow databases ready"
