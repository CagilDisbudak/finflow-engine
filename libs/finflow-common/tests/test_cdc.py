"""CDC outbox publisher: sweeper checkpoints, connector config, mode switch.

CDC outbox yayımlayıcısı: süpürücü kontrol noktaları, bağlayıcı ayarı, mod geçişi."""

import pytest

from finflow_common.outbox.cdc import (
    CdcSweeper,
    connector_config,
    connector_name,
    outbox_publisher,
    parse_lsn,
    slot_name,
)


class FakeDb:
    """Interprets the three statements the sweeper sends. / Süpürücünün gönderdiği üç ifadeyi yorumlar."""

    def __init__(self):
        self.slot_lsn: str | None = None
        self.wal_lsn = "0/100"
        self.rows: dict[int, str] = {}  # id → status

    def __call__(self, sql, params):
        if "pg_replication_slots" in sql:
            return [] if self.slot_lsn is None else [(self.slot_lsn,)]
        if sql.startswith("UPDATE"):
            hit = [i for i in params["ids"] if self.rows.get(i) == "PENDING"]
            for i in hit:
                self.rows[i] = "PUBLISHED"
            return [(i,) for i in hit]
        if "pg_current_wal_lsn" in sql:
            pending = sorted(i for i, s in self.rows.items() if s == "PENDING" and i not in params["known"])
            return [(self.wal_lsn, pending[: params["batch"]])]
        raise AssertionError(sql)


def test_lsn_parsing_orders_positions():
    assert parse_lsn("0/100") < parse_lsn("0/200") < parse_lsn("1/0")
    assert parse_lsn("16/B374D848") == (0x16 << 32) + 0xB374D848


def test_rows_are_published_only_after_the_slot_confirmed_their_checkpoint():
    db = FakeDb()
    sweeper = CdcSweeper(db, "payment-service", min_interval=0)
    db.rows = {1: "PENDING", 2: "PENDING"}
    assert sweeper.tick() == 0  # no slot yet: nothing is assumed published
    assert not sweeper.checkpoints
    db.slot_lsn = "0/50"
    db.wal_lsn = "0/100"
    assert sweeper.tick() == 0  # checkpoint at 0/100 recorded for rows 1, 2
    assert [c.ids for c in sweeper.checkpoints] == [[1, 2]]
    db.rows[3] = "PENDING"
    db.wal_lsn = "0/180"
    db.slot_lsn = "0/99"  # Debezium has not passed 0/100 yet
    assert sweeper.tick() == 0
    assert [c.ids for c in sweeper.checkpoints] == [[1, 2], [3]]  # row 3 in its own, later checkpoint
    db.slot_lsn = "0/100"
    assert sweeper.tick() == 2
    assert db.rows == {1: "PUBLISHED", 2: "PUBLISHED", 3: "PENDING"}
    db.slot_lsn = "0/200"
    assert sweeper.tick() == 1
    assert set(db.rows.values()) == {"PUBLISHED"}


def test_a_row_listed_once_is_not_listed_again():
    db = FakeDb()
    db.slot_lsn, db.rows = "0/0", {1: "PENDING"}
    sweeper = CdcSweeper(db, "ledger-service", min_interval=0)
    sweeper.tick()
    sweeper.tick()
    assert [c.ids for c in sweeper.checkpoints] == [[1]]


def test_ticks_are_throttled():
    db = FakeDb()
    db.slot_lsn, db.rows = "0/0", {1: "PENDING"}
    sweeper = CdcSweeper(db, "ledger-service", min_interval=60)
    sweeper.tick()
    sweeper.tick()
    assert len(sweeper.checkpoints) == 1


def test_the_first_tick_runs_on_a_freshly_booted_host(monkeypatch):
    """monotonic() counts from boot: a CI runner up for 20 s must not throttle the first tick (min_interval 60).
    Yeni açılmış makinede ilk tur kısılmamalı."""
    monkeypatch.setattr("finflow_common.outbox.cdc.time.monotonic", lambda: 20.0)
    db = FakeDb()
    db.slot_lsn, db.rows = "0/0", {1: "PENDING"}
    sweeper = CdcSweeper(db, "ledger-service", min_interval=60)
    sweeper.tick()
    assert len(sweeper.checkpoints) == 1


def test_connector_routes_the_outbox_row_and_drops_heartbeats():
    cfg = connector_config("payment-service", "finflow_payment")
    assert cfg["slot.name"] == slot_name("payment-service") == "finflow_payment_service_outbox"
    assert cfg["transforms.outbox.route.by.field"] == "topic"
    assert cfg["transforms.outbox.table.field.event.payload"] == "payload"
    assert cfg["transforms.outbox.table.field.event.key"] == "message_key"
    assert cfg["skipped.operations"] == "u,d,t"
    assert "status = 'PENDING'" in cfg["snapshot.select.statement.overrides.public.outbox_messages"]
    assert cfg["predicates.isHeartbeatRow.pattern"] == r"cdc\.payment_service\.public\.cdc_heartbeat"
    assert connector_name("orchestrator-service") == "finflow-outbox-orchestrator-service"


@pytest.mark.parametrize(("value", "expected"), [(None, "relay"), ("cdc", "cdc"), ("CDC", "cdc"), ("x", "relay")])
def test_publisher_mode(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("OUTBOX_PUBLISHER", raising=False)
    else:
        monkeypatch.setenv("OUTBOX_PUBLISHER", value)
    assert outbox_publisher() == expected
