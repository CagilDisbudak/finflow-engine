"""Sample DB connections and Kafka consumer lag during a load test.

Yük testi sırasında veritabanı bağlantılarını ve Kafka tüketici gecikmesini örnekler.
Usage / Kullanım: .venv/bin/python loadtest/monitor.py --seconds 200 --out loadtest/results/raw/monitor-u100.csv
"""

from __future__ import annotations

import argparse
import csv
import subprocess
import time
from datetime import UTC, datetime

from finflow_common.messaging.topics import consumer_lag


def db_connections() -> dict[str, int]:
    sql = "SELECT datname, count(*) FROM pg_stat_activity WHERE datname LIKE 'finflow_%' GROUP BY datname"
    out = subprocess.run(
        [
            "docker",
            "compose",
            "exec",
            "-T",
            "postgres",
            "psql",
            "-U",
            "finflow",
            "-d",
            "postgres",
            "-At",
            "-F",
            ",",
            "-c",
            sql,
        ],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    result = {}
    for line in out.strip().splitlines():
        name, _, count = line.partition(",")
        if count.isdigit():
            result[name] = int(count)
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=200)
    parser.add_argument("--interval", type=float, default=5.0)
    parser.add_argument("--bootstrap", default="127.0.0.1:19094")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    deadline = time.time() + args.seconds
    with open(args.out, "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            ["timestamp", "db_connections_total", "db_connections_by_db", "kafka_total_lag", "kafka_lag_by_group"]
        )
        while time.time() < deadline:
            conns = db_connections()
            try:
                lag_rows = consumer_lag(args.bootstrap)
            except Exception:
                lag_rows = []
            by_group: dict[str, int] = {}
            for row in lag_rows:
                by_group[row["group"]] = by_group.get(row["group"], 0) + row["lag"]
            writer.writerow(
                [datetime.now(UTC).isoformat(), sum(conns.values()), conns, sum(by_group.values()), by_group]
            )
            fh.flush()
            time.sleep(args.interval)


if __name__ == "__main__":
    main()
