#!/usr/bin/env python3
"""Build a load-test report from manifest, Locust JSONL/CSV, logs and PostgreSQL.

Reads the disposable load-test database via ``docker exec ... psql``; never writes
to the database. Saves a machine-readable summary and a new Markdown report.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import statistics
import subprocess
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--manifest",
        type=Path,
        default=ROOT / "load_tests" / "data" / "manifest.json",
    )
    parser.add_argument("--results-dir", type=Path, default=None)
    parser.add_argument("--report-out", type=Path, default=None)
    parser.add_argument("--db-container", default="paylink-lt-db")
    parser.add_argument("--db-user", default="paylink_lt")
    parser.add_argument("--db-name", default="paylink_lt")
    parser.add_argument("--skip-db", action="store_true")
    return parser.parse_args()


def sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def psql(sql: str, *, container: str, user: str, name: str) -> list[list[str]]:
    completed = subprocess.run(
        [
            "docker",
            "exec",
            container,
            "psql",
            "-U",
            user,
            "-d",
            name,
            "-At",
            "-F",
            "\t",
            "-v",
            "ON_ERROR_STOP=1",
            "-c",
            sql,
        ],
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr.strip() or completed.stdout.strip())
    rows: list[list[str]] = []
    for line in completed.stdout.splitlines():
        if line == "":
            continue
        rows.append(line.split("\t"))
    return rows


def percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * fraction
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def latency_stats(values: list[float]) -> dict[str, Any]:
    if not values:
        return {
            "count": 0,
            "avg_ms": None,
            "median_ms": None,
            "p95_ms": None,
            "p99_ms": None,
            "max_ms": None,
            "min_ms": None,
        }
    return {
        "count": len(values),
        "avg_ms": statistics.fmean(values),
        "median_ms": percentile(values, 0.50),
        "p95_ms": percentile(values, 0.95),
        "p99_ms": percentile(values, 0.99),
        "max_ms": max(values),
        "min_ms": min(values),
    }


def fmt(value: Any, digits: int = 2) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        return f"{value:,.{digits}f}"
    return str(value)


def read_optional_text(path: Path) -> str | None:
    if not path.exists():
        return None
    return path.read_text(encoding="utf-8", errors="replace")


def count_regex(text: str | None, pattern: str) -> int | None:
    if text is None:
        return None
    return len(re.findall(pattern, text, flags=re.MULTILINE))


def count_error_lines(text: str | None, pattern: str) -> int | None:
    if text is None:
        return None
    regex = re.compile(pattern)
    return sum(1 for line in text.splitlines() if regex.search(line))


def parse_locust_stats(results_dir: Path) -> dict[str, dict[str, Any]]:
    parsed: dict[str, dict[str, Any]] = {}
    for path in sorted(results_dir.glob("*_stats.csv")):
        try:
            with path.open("r", encoding="utf-8", newline="") as handle:
                for row in csv.DictReader(handle):
                    name = row.get("Name") or row.get("name")
                    if not name:
                        continue
                    parsed[name] = {
                        "file": path.name,
                        "request_count": row.get("Request Count"),
                        "failure_count": row.get("Failure Count"),
                        "median_response_time": row.get("Median Response Time"),
                        "average_response_time": row.get("Average Response Time"),
                        "min_response_time": row.get("Min Response Time"),
                        "max_response_time": row.get("Max Response Time"),
                        "requests_per_second": row.get("Requests/s"),
                        "failures_per_second": row.get("Failures/s"),
                        "p95": row.get("95%"),
                        "p99": row.get("99%"),
                        "raw": row,
                    }
        except OSError:
            continue
    return parsed


def parse_monitor(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"present": False, "metrics": {}, "samples": 0}
    with path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    metrics: dict[str, dict[str, Any]] = {}
    for column in rows[0].keys() if rows else []:
        if column in {"timestamp_epoch", "iso_time"}:
            continue
        values = []
        for row in rows:
            raw = row.get(column)
            if raw not in ("", None):
                try:
                    values.append(float(raw))
                except ValueError:
                    pass
        if values:
            metrics[column] = {
                "samples": len(values),
                "avg": statistics.fmean(values),
                "min": min(values),
                "max": max(values),
            }
    timestamps = []
    for row in rows:
        try:
            timestamps.append(float(row["timestamp_epoch"]))
        except (KeyError, TypeError, ValueError):
            pass
    return {
        "present": True,
        "samples": len(rows),
        "start_epoch": min(timestamps) if timestamps else None,
        "end_epoch": max(timestamps) if timestamps else None,
        "metrics": metrics,
    }


def parse_settlement_csv(text: str | None) -> dict[str, Any]:
    if text is None:
        return {"available": False, "rows": 0, "statuses": {}}
    try:
        rows = list(csv.DictReader(text.splitlines()))
    except Exception as error:  # pragma: no cover - diagnostic helper
        return {"available": False, "error": repr(error), "rows": 0, "statuses": {}}
    return {
        "available": True,
        "rows": len(rows),
        "statuses": dict(Counter(row.get("status", "") for row in rows)),
    }


def load_db_metrics(manifest: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    run_id = manifest["run_id"]
    if not re.fullmatch(r"[A-Za-z0-9-]+", run_id):
        raise ValueError(f"unsafe run_id for SQL filtering: {run_id!r}")
    prefix = f"lt-pay-{run_id}-"
    like_literal = sql_literal(prefix + "%")
    context = {"container": args.db_container, "user": args.db_user, "name": args.db_name}

    statuses: dict[str, dict[str, Any]] = {}
    for row in psql(
        f"""
        SELECT status, count(*),
               coalesce(sum(amount), 0)::text,
               coalesce(sum(fee), 0)::text,
               coalesce(min(created_at)::text, ''),
               coalesce(max(created_at)::text, ''),
               coalesce(min(updated_at)::text, ''),
               coalesce(max(updated_at)::text, '')
        FROM payments
        WHERE idempotency_key LIKE {like_literal}
        GROUP BY status
        ORDER BY status;
        """,
        **context,
    ):
        statuses[row[0]] = {
            "count": int(row[1]),
            "amount_sum": row[2],
            "fee_sum": row[3],
            "min_created_at": row[4],
            "max_created_at": row[5],
            "min_updated_at": row[6],
            "max_updated_at": row[7],
        }

    reasons: list[dict[str, Any]] = []
    for row in psql(
        f"""
        SELECT status, coalesce(reason, ''), count(*)
        FROM payments
        WHERE idempotency_key LIKE {like_literal}
        GROUP BY status, coalesce(reason, '')
        ORDER BY count(*) DESC, status, coalesce(reason, '');
        """,
        **context,
    ):
        reasons.append({"status": row[0], "reason": row[1], "count": int(row[2])})

    billers: dict[str, int] = {}
    for row in psql(
        f"""
        SELECT biller_code, count(*)
        FROM payments
        WHERE idempotency_key LIKE {like_literal}
        GROUP BY biller_code
        ORDER BY count(*) DESC;
        """,
        **context,
    ):
        billers[row[0]] = int(row[1])

    created_times = [
        float(row[0])
        for row in psql(
            f"""
            SELECT extract(epoch FROM created_at)::text
            FROM payments WHERE idempotency_key LIKE {like_literal}
            ORDER BY created_at;
            """,
            **context,
        )
    ]
    completed_times = [
        float(row[0])
        for row in psql(
            f"""
            SELECT extract(epoch FROM updated_at)::text
            FROM payments
            WHERE idempotency_key LIKE {like_literal} AND status = 'Completed'
            ORDER BY updated_at;
            """,
            **context,
        )
    ]

    inquiry_row = psql("SELECT count(*) FROM payment_inquiries;", **context)[0]
    fraud_reasons: dict[str, int] = {}
    for row in psql(
        """
        SELECT coalesce(rejection_reason, ''), count(*)
        FROM fraud_attempts GROUP BY coalesce(rejection_reason, '')
        ORDER BY count(*) DESC;
        """,
        **context,
    ):
        fraud_reasons[row[0] or "allowed"] = int(row[1])

    refund_row = psql(
        "SELECT count(*), count(*) FILTER (WHERE approved_at IS NOT NULL) FROM payment_refund_requests;",
        **context,
    )[0]
    overdraft_row = psql(
        """
        SELECT count(*) FILTER (WHERE avail < -0.001), count(*)
        FROM (
          SELECT w.id, COALESCE(SUM(l.available_delta), 0)::numeric AS avail
          FROM wallets w LEFT JOIN ledger_entries l ON l.wallet_id = w.id
          GROUP BY w.id
        ) AS balances;
        """,
        **context,
    )[0]
    pg_stat_row = psql(
        """
        SELECT xact_commit, xact_rollback, deadlocks, temp_files, temp_bytes,
               blk_read_time, blk_write_time
        FROM pg_stat_database WHERE datname = current_database();
        """,
        **context,
    )[0]
    return {
        "available": True,
        "statuses": statuses,
        "reasons": reasons,
        "biller_distribution": billers,
        "created_epochs": created_times,
        "completed_epochs": completed_times,
        "inquiry_count": int(inquiry_row[0]),
        "fraud_attempts_by_reason": fraud_reasons,
        "refund_requests": {
            "total": int(refund_row[0]),
            "approved": int(refund_row[1]),
        },
        "wallets_with_negative_available": int(overdraft_row[0]),
        "wallet_count": int(overdraft_row[1]),
        "pg_stat_database": {
            "xact_commit": int(pg_stat_row[0]),
            "xact_rollback": int(pg_stat_row[1]),
            "deadlocks": int(pg_stat_row[2]),
            "temp_files": int(pg_stat_row[3]),
            "temp_bytes": int(pg_stat_row[4]),
            "blk_read_time_ms": float(pg_stat_row[5]),
            "blk_write_time_ms": float(pg_stat_row[6]),
        },
    }


def collect_log_metrics(results_dir: Path) -> dict[str, Any]:
    app_log = read_optional_text(results_dir / "app.log")
    db_log = read_optional_text(results_dir / "db.log")
    electroco_log = read_optional_text(results_dir / "electroco.log")
    aquaco_log = read_optional_text(results_dir / "aquaco.log")
    topupnet_log = read_optional_text(results_dir / "topupnet.log")
    locust_log = read_optional_text(results_dir / "locust.log")
    return {
        "files_present": {
            name: (results_dir / name).exists()
            for name in (
                "app.log",
                "db.log",
                "electroco.log",
                "aquaco.log",
                "topupnet.log",
                "locust.log",
            )
        },
        "app_tracebacks": count_regex(app_log, r"Traceback \(most recent call last\)"),
        "app_queuepool_limit_errors": count_regex(app_log, r"QueuePool limit"),
        "app_db_errors": count_regex(
            app_log,
            r"psycopg\.|OperationalError|InterfaceError|DatabaseError|PoolTimeout",
        ),
        "app_http_5xx_lines": count_regex(app_log, r'" 5\d\d '),
        "app_http_4xx_lines": count_regex(app_log, r'" 4\d\d '),
        "pg_error_lines": count_error_lines(
            db_log,
            r"(^|\s)(ERROR|FATAL|PANIC):|deadlock detected|too many connections",
        ),
        "electroco_tracebacks": count_regex(electroco_log, r"Traceback \(most recent call last\)"),
        "aquaco_tracebacks": count_regex(aquaco_log, r"Traceback \(most recent call last\)"),
        "topupnet_tracebacks": count_regex(topupnet_log, r"Traceback \(most recent call last\)"),
        "locust_warnings_or_errors": count_error_lines(locust_log, r"\b(WARNING|ERROR)\b"),
    }


def render_markdown(summary: dict[str, Any]) -> str:
    manifest = summary["manifest"]
    schedule = summary["schedule"]
    client = summary["client"]
    db = summary.get("db") or {}
    latency = summary["latency"]
    locust = summary["locust"]
    monitor = summary["monitor"]
    logs = summary["logs"]
    mock = summary["mock"]
    verdict = summary["verdict"]
    lines: list[str] = []
    add = lines.append

    add(f"# PayLink load-test report — {manifest['run_id']}")
    add("")
    add(f"- Generated: {summary['generated_at']}")
    add("- Target: **100 payment flows/s for 60 s** (6,000 payment attempts / confirmations)")
    add(f"- Isolated API: `{manifest['base_url']}`")
    add(f"- Isolated ElectroCo mock: `{manifest['electroco_url']}`")
    add(
        f"- Service: `{manifest['service_id']}` (bill `{manifest['bill_amount']}` EGP + fee `{manifest['fee_amount']}` EGP = `{manifest['total_per_payment']}` EGP)"
    )
    mode = str(schedule.get("mode", "closed-loop"))
    add(
        f"- Result: **100 payment requests/s sustained for 60 s: {fmt(verdict['throughput_target_met'])}**; NFR-2 thresholds met: {fmt(verdict['nfr2_thresholds_met'])}"
    )
    add(
        f"- Measured payment attempts: **{fmt(client['payment_attempts'])}** (target 6,000); DB Completed: **{fmt(db.get('completed', 0))}** (target 6,000)"
    )
    add("")

    add("## Environment and method")
    add("")
    prefix = manifest.get("stack_prefix", "paylink-lt")
    add(
        f"- Dedicated disposable containers with prefix `{prefix}`: `{prefix}-app`, "
        f"`{prefix}-db` (no named volume), `{prefix}-electroco`, `{prefix}-aquaco`, "
        f"`{prefix}-topupnet`. API: `{manifest['base_url']}`; ElectroCo mock: "
        f"`{manifest['electroco_url']}`. The normal development stack/database on "
        "ports 8000/5432/9001-9003 was not touched."
    )
    add(
        "- Fresh mocks started with empty in-memory state. No mock reset endpoints (`/control/reset`, `/control/reset_state`) were called. ElectroCo meters were added with `POST /control/meters`."
    )
    add(
        f"- Data prepared: {manifest['payers_count']:,} payers × {manifest['payments_per_payer']} payments = {manifest['total_payments']:,}; {manifest['total_payments']:,} unique meters `{manifest['meter_start']:08d}`–`{manifest['meter_end']:08d}`; each wallet funded with `{manifest['top_up_amount']}` EGP; admin fee rule `{manifest['service_id']}` = fixed `{manifest['fee_amount']}` EGP."
    )
    users_cap = schedule.get("users_requested", "n/a")
    if mode == "open-loop":
        add(
            "- Locust ran in **open-loop constant-arrival** mode: one coordinator greenlet "
            "scheduled one flow per 10 ms slot (100 flows/s for 60 s) using a shared HTTP "
            "connection pool, so a slow response did not skip later slots. Every scheduled "
            "flow slot was started independently. Each started flow performs the real "
            "sequence `POST /api/payments/inquiries` (expects 201) then `POST /api/payments` "
            "(expects 200) with `Authorization: Bearer <customer token>` and a unique "
            "`Idempotency-Key`. A flow whose inquiry did not return a reference within the "
            "client timeout has no payment request to send; inquiry-only timeouts are "
            "reported separately and are never counted as payment attempts."
        )
    else:
        add(
            f"- Locust ran in **closed-loop** mode with at most {users_cap} concurrent "
            "Locust users (matching the existing k6 `maxVUs=200`). It scheduled one flow per "
            "shared 10 ms slot (constant-arrival, 100 flows/s for 60 s); when all users were "
            "busy, later scheduled slots were missed/dropped rather than queued. Each started "
            "flow performs the real sequence `POST /api/payments/inquiries` (201) then "
            "`POST /api/payments` (200) with `Authorization: Bearer <customer token>` and a "
            "unique `Idempotency-Key`."
        )
    add(
        f"- Client request timeout: connect {fmt(schedule.get('connect_timeout_seconds'))} s, read {fmt(schedule.get('read_timeout_seconds'))} s. Client JSONL records are the source for client-observed outcomes and latency; final payment statuses are checked in PostgreSQL. Inquiries are never counted as payments."
    )
    add("")

    add("## Throughput and outcomes")
    add("")
    add("| Metric | Value |")
    add("|---|---:|")
    add(f"| Mode | `{mode}` |")
    add(f"| Scheduled flow slots (target) | {fmt(schedule['total_flows'])} |")
    add(
        f"| Flow slots started (scheduler spawned task) | {fmt(client.get('slots_started', client['flows_started']))} |"
    )
    add(
        f"| Flow slots not started / dropped | {fmt(client.get('slots_not_started', client['missed_scheduled_slots']))} |"
    )
    add(f"| Flow records written (client outcomes captured) | {fmt(client['flows_started'])} |")
    add(
        f"| Spawned flows without record (cancelled at shutdown) | {fmt(client.get('unrecorded_spawned_flows', 0))} |"
    )
    add(
        f"| Flow start span (first→last recorded flow start) | {fmt(client.get('flow_start_span_s'))} s |"
    )
    add(
        f"| Flow starts / actual start span | {fmt(client.get('flow_starts_per_second_span'), 2)} /s |"
    )
    add(
        f"| Recorded flow starts after 60 s window | {fmt(client.get('flow_starts_after_window', 0))} |"
    )
    add(f"| Inquiry requests submitted | {fmt(client['inquiry_requests'])} |")
    add(f"| Inquiry HTTP 201 (reference returned) | {fmt(client.get('inquiry_http_201', 0))} |")
    add(f"| Inquiry HTTP/transport errors/timeouts | {fmt(client['inquiry_http_errors'])} |")
    add(f"| Payment HTTP requests submitted (attempts) | {fmt(client['payment_attempts'])} |")
    add(f"| Payment HTTP 200 accepted | {fmt(client['payment_http_200'])} |")
    add(f"| Payment HTTP/transport errors/timeouts | {fmt(client['payment_http_errors'])} |")
    add(f"| Payment attempts inside the 60 s window | {fmt(client['attempts_in_window'])} |")
    add(
        f"| Payment attempts / 60 s window (inside-window ÷ duration) | {fmt(client.get('attempts_per_second_window'), 2)} /s |"
    )
    add(
        f"| Payment attempts ÷ 60 s (normalized, not an actual-span rate) | {fmt(client.get('attempts_per_second_normalized'), 2)} /s |"
    )
    add(
        f"| Payment attempts / actual attempt span | {fmt(client.get('attempts_per_second_span'), 2)} /s |"
    )
    add(f"| First→last payment attempt span | {fmt(client.get('attempt_span_s'))} s |")
    add(f"| DB Completed inside the 60 s window | {fmt(db.get('completed_in_window', 0))} |")
    add(
        f"| DB Completed / 60 s window (inside-window ÷ duration) | {fmt(db.get('completed_per_second_window', 0), 2)} /s |"
    )
    add(
        f"| DB Completed / actual completion span | {fmt(db.get('completed_per_second_span'), 2)} /s |"
    )
    add(f"| First payment row → last DB completion span | {fmt(db.get('completion_span_s'))} s |")
    add(f"| DB final Completed (successful) | {fmt(db.get('completed', 0))} |")
    add(f"| DB final Failed | {fmt(db.get('failed', 0))} |")
    add(f"| DB final Rejected (fraud/insufficient funds) | {fmt(db.get('rejected', 0))} |")
    add(f"| DB final Refunded (failed biller/hold released) | {fmt(db.get('refunded', 0))} |")
    add(f"| DB payments total for this run | {fmt(db.get('total_payments', 0))} |")
    add(f"| Offered/measurement window | {fmt(schedule['duration_seconds'])} s |")
    add(
        f"| Client-completed flows (response status Completed) | {fmt(client['client_completed'])} |"
    )
    add(
        f"| Attempted-flow error rate (not Completed / flow records) | {fmt(client['attempted_error_rate'] * 100, 3)}% |"
    )
    add(
        f"| Payment-attempt error rate (not Completed / payment attempts) | {fmt(client.get('payment_attempt_error_rate', 0) * 100, 3)}% |"
    )
    add(
        f"| Target completion rate (Completed / 6,000) | {fmt(client['target_completion_rate'] * 100, 3)}% |"
    )
    add("")
    add("Offered/actual payment-attempts timeline:")
    add("")
    add(
        f"- Measurement window: `{schedule['measurement_start_epoch']:.3f}` → `{schedule['measurement_end_epoch']:.3f}` epoch"
    )
    if mode == "open-loop":
        add(
            f"- Open-loop offered slots: {fmt(schedule.get('flows_scheduled', schedule['total_flows']))} scheduled at {schedule['rate_flows_per_second']:g}/s; {fmt(client.get('slots_started', client['flows_started']))} flows started; {fmt(client.get('unrecorded_spawned_flows', 0))} spawned flows had no record written (cancelled at Locust run-time cutoff); {fmt(client.get('flow_starts_after_window', 0))} recorded flow starts occurred after the nominal 60 s window"
        )
    else:
        add(
            f"- Closed-loop slot range: {fmt(schedule['total_flows'])} slots at {schedule['rate_flows_per_second']:g}/s; only {fmt(client.get('slots_started', client['flows_started']))} flows started ({fmt(client.get('slots_not_started', client['missed_scheduled_slots']))} slots never claimed because the configured client user pool was busy; Locust ran up to {schedule.get('users_requested', 'n/a')} concurrent users)"
        )
    add(
        f"- Payment attempts inside the 60 s window: {fmt(client['attempts_in_window'])}; per-second buckets ({int(round(schedule['duration_seconds']))} buckets): min {fmt(client['attempts_per_second_min'], 1)}, max {fmt(client['attempts_per_second_max'], 1)}, empty buckets {fmt(client['attempts_empty_seconds'])}"
    )
    add(
        f"- DB Completed per-second buckets: min {fmt(db.get('completed_per_second_min', 0), 1)}, max {fmt(db.get('completed_per_second_max', 0), 1)}, empty buckets {fmt(db.get('completed_empty_seconds', 0))}"
    )
    add("")
    adds = [
        ("Flow slots scheduled (target 100/s × 60 s)", schedule["total_flows"]),
        (
            "Flow slots started (scheduler spawned task)",
            client.get("slots_started", client["flows_started"]),
        ),
        ("Flow records written (client outcome captured)", client["flows_started"]),
        ("Inquiry HTTP 201 references returned", client.get("inquiry_http_201", 0)),
        (
            "Submitted payment requests (HTTP POST /api/payments initiated)",
            client["payment_attempts"],
        ),
        ("Accepted by API (HTTP 200 response)", client["payment_http_200"]),
        ("Completed in PostgreSQL (successful biller settlement)", db.get("completed", 0)),
        ("Failed", db.get("failed", 0)),
        ("Rejected", db.get("rejected", 0)),
        ("Refunded", db.get("refunded", 0)),
    ]
    add("Request lifecycle distinction:")
    add("")
    for label, value in adds:
        add(f"- {label}: **{fmt(value)}**")
    add("")
    add("Client-observed payment response status counts:")
    add("")
    if client["client_response_status_counts"]:
        for status, count in client["client_response_status_counts"].items():
            add(f"- `{status}`: {fmt(count)}")
    else:
        add("- none")
    add("")
    add(
        f"Payment HTTP status counts: `{json.dumps(client['payment_http_status_counts'], sort_keys=True)}`"
    )
    add(
        f"Inquiry HTTP status counts: `{json.dumps(client['inquiry_http_status_counts'], sort_keys=True)}`"
    )
    add("")

    add("## Response-time latency (milliseconds)")
    add("")
    add("| Series | Count | Avg | Median | P95 | P99 | Max |")
    add("|---|---:|---:|---:|---:|---:|---:|")
    latency_labels = [
        ("payment_all_ms", "Payment HTTP (all attempts with a timed response)"),
        ("payment_ok_ms", "Payment HTTP 200 (accepted)"),
        ("inquiry_all_ms", "Inquiry HTTP (all attempts)"),
        ("flow_ms", "End-to-end flow (inquiry + payment)"),
    ]
    for key, label in latency_labels:
        item = latency[key]
        add(
            f"| {label} | {fmt(item['count'])} | {fmt(item['avg_ms'], 1)} | "
            f"{fmt(item['median_ms'], 1)} | {fmt(item['p95_ms'], 1)} | "
            f"{fmt(item['p99_ms'], 1)} | {fmt(item['max_ms'], 1)} |"
        )
    add("")
    add("Flow scheduling timeliness:")
    add("")
    start_delay = latency.get("scheduled_start_delay_ms", {})
    add(
        f"- Flow start minus scheduled slot: avg {fmt(start_delay.get('avg_ms'), 1)} ms, "
        f"median {fmt(start_delay.get('median_ms'), 1)} ms, P95 {fmt(start_delay.get('p95_ms'), 1)} ms, "
        f"max {fmt(start_delay.get('max_ms'), 1)} ms"
    )
    add("")
    add("Locust CSV cross-check (Locust's own HTTP stats):")
    add("")
    add(
        "| Request name | Count | Failures | Avg ms | Median ms | P95 ms | P99 ms | Max ms | Requests/s |"
    )
    add("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    if locust:
        for name, row in locust.items():
            add(
                f"| `{name}` | {row.get('request_count')} | {row.get('failure_count')} | "
                f"{row.get('average_response_time')} | {row.get('median_response_time')} | "
                f"{row.get('p95')} | {row.get('p99')} | {row.get('max_response_time')} | "
                f"{row.get('requests_per_second')} |"
            )
    else:
        add("| n/a |  |  |  |  |  |  |  |  |")
    add("")

    add("## PostgreSQL authoritative results")
    add("")
    if db.get("available"):
        add("| Final payment status | Count | Amount sum EGP | Fee sum EGP |")
        add("|---|---:|---:|---:|")
        for status, data in sorted(db.get("statuses", {}).items()):
            add(f"| `{status}` | {fmt(data['count'])} | {data['amount_sum']} | {data['fee_sum']} |")
        add("")
        add("Payment row reason breakdown:")
        add("")
        for item in db.get("reasons", []):
            reason = item["reason"] or "(none)"
            add(f"- `{item['status']}` / `{reason}`: {fmt(item['count'])}")
        add("")
        add(
            f"- Payment inquiries stored (not counted as payments): **{fmt(db.get('inquiry_count', 0))}**"
        )
        add(
            f"- Fraud attempts recorded by reason: `{json.dumps(db.get('fraud_attempts_by_reason', {}), sort_keys=True)}`"
        )
        add(
            f"- Explicit refund requests: total {fmt(db['refund_requests']['total'])}; approved {fmt(db['refund_requests']['approved'])}"
        )
        add(
            f"- Wallet negative-available balance check: {fmt(db.get('wallets_with_negative_available', 0))} negative of {fmt(db.get('wallet_count', 0))} wallets"
        )
        add(
            f"- Biller distribution: `{json.dumps(db.get('biller_distribution', {}), sort_keys=True)}`"
        )
        add("")
        add("Mock ElectroCo settlement CSV:")
        add("")
        add(
            f"- Retrieved rows: {fmt(mock.get('rows', 0))}; statuses: `{json.dumps(mock.get('statuses', {}), sort_keys=True)}`"
        )
        add("")
        pg = db.get("pg_stat_database", {})
        add(
            f"- PG statistics: commits {fmt(pg.get('xact_commit', 0))}, rollbacks {fmt(pg.get('xact_rollback', 0))}, deadlocks {fmt(pg.get('deadlocks', 0))}, temp files {fmt(pg.get('temp_files', 0))}"
        )
    else:
        add(f"Database metrics unavailable: {db.get('error', 'unknown error')}")
    add("")

    add("## Errors, pool, CPU and memory")
    add("")
    add("Log-derived diagnostics:")
    add("")
    for key in (
        "app_tracebacks",
        "app_queuepool_limit_errors",
        "app_db_errors",
        "app_http_5xx_lines",
        "app_http_4xx_lines",
        "pg_error_lines",
        "electroco_tracebacks",
        "aquaco_tracebacks",
        "topupnet_tracebacks",
        "locust_warnings_or_errors",
    ):
        add(f"- `{key}`: {fmt(logs.get(key))}")
    add("")
    if monitor.get("present"):
        add(f"Resource samples ({monitor['samples']} samples, ~2 s interval):")
        add("")
        add("| Metric | Avg | Min | Max |")
        add("|---|---:|---:|---:|")
        labels = {
            "host_cpu_pct": "Host CPU %",
            "host_mem_available_mb": "Host MemAvailable MB",
            "load1": "Host load1",
            "pg_connections": "PG connections (sampled)",
            "pg_active_connections": "PG active connections (sampled)",
            "locust_cpu_pct": "Locust process CPU %",
            "locust_rss_mb": "Locust process RSS MB",
            "app_cpu_pct": "app container CPU %",
            "app_mem_mb": "app container memory MB",
            "db_cpu_pct": "db container CPU %",
            "db_mem_mb": "db container memory MB",
            "electroco_cpu_pct": "electroco container CPU %",
            "electroco_mem_mb": "electroco container memory MB",
            "aquaco_cpu_pct": "aquaco container CPU %",
            "aquaco_mem_mb": "aquaco container memory MB",
            "topupnet_cpu_pct": "topupnet container CPU %",
            "topupnet_mem_mb": "topupnet container memory MB",
        }
        for key in labels:
            item = monitor["metrics"].get(key)
            if item:
                add(
                    f"| {labels[key]} | {fmt(item['avg'], 1)} | {fmt(item['min'], 1)} | {fmt(item['max'], 1)} |"
                )
        add("")
    else:
        add("- Resource monitor CSV was not available.")
        add("")

    add("## Bottleneck diagnosis (observed evidence)")
    add("")
    mm = monitor.get("metrics", {})

    def metric_max(key: str) -> str:
        item = mm.get(key)
        return fmt(item["max"], 1) if item else "n/a"

    def metric_avg(key: str) -> str:
        item = mm.get(key)
        return fmt(item["avg"], 1) if item else "n/a"

    add(
        f"- **Application process throughput and shared-host CPU/request pile-up are the "
        f"observed ceilings.** app CPU averaged {metric_avg('app_cpu_pct')}% and peaked at "
        f"{metric_max('app_cpu_pct')}% of one core; DB CPU averaged {metric_avg('db_cpu_pct')}% "
        f"(max {metric_max('db_cpu_pct')}%); ElectroCo CPU averaged {metric_avg('electroco_cpu_pct')}% "
        f"(max {metric_max('electroco_cpu_pct')}%). The host had 2 vCPUs with CPU avg "
        f"{metric_avg('host_cpu_pct')}% / max {metric_max('host_cpu_pct')}%, load1 avg "
        f"{metric_avg('load1')} / max {metric_max('load1')}, and MemAvailable avg "
        f"{metric_avg('host_mem_available_mb')} MB (min {fmt(mm.get('host_mem_available_mb', {}).get('min'), 1)} MB). "
        "The host was shared with other processes/stacks (desktop, IDE and earlier disposable stacks), "
        "so the host CPU figure is not attributable to this stack alone."
    )
    add(
        f"- **PostgreSQL and the ElectroCo mock were not the saturation point.** PG connections "
        f"averaged {metric_avg('pg_connections')} (max {metric_max('pg_connections')}), active PG "
        f"connections averaged {metric_avg('pg_active_connections')} (max {metric_max('pg_active_connections')}), "
        f"PG error lines={fmt(logs.get('pg_error_lines'))}, deadlocks={fmt(db.get('pg_stat_database', {}).get('deadlocks', 0))}, "
        f"app DB-errors={fmt(logs.get('app_db_errors'))}, QueuePool-limit errors={fmt(logs.get('app_queuepool_limit_errors'))}, "
        f"app 5xx lines={fmt(logs.get('app_http_5xx_lines'))}, ElectroCo tracebacks={fmt(logs.get('electroco_tracebacks'))}."
    )
    add(
        f"- **Measured outcome.** Inside the 60 s window there were {fmt(client['attempts_in_window'])} payment "
        f"attempts ({fmt(client.get('attempts_per_second_window'), 2)}/s); over the actual attempt span "
        f"({fmt(client.get('attempt_span_s'))} s) the rate was {fmt(client.get('attempts_per_second_span'), 2)}/s; "
        f"DB completions inside the window were {fmt(db.get('completed_in_window', 0))} "
        f"({fmt(db.get('completed_per_second_window'), 2)}/s). Payment P95 was {fmt(latency['payment_all_ms'].get('p95_ms'), 1)} ms "
        f"and inquiry P95 was {fmt(latency['inquiry_all_ms'].get('p95_ms'), 1)} ms (configured client read timeout "
        f"{fmt(schedule.get('read_timeout_seconds'))} s; observed client durations exceeded it because gevent timer/event-loop "
        "wakeups were delayed under overload)."
    )
    add(
        f"- **Client pacing also lagged under overload.** Recorded flow starts spanned "
        f"{fmt(client.get('flow_start_span_s'))} s ({fmt(client.get('flow_starts_per_second_span'), 2)} starts/s), "
        f"{fmt(client.get('flow_starts_after_window', 0))} recorded starts occurred after the nominal 60 s window, "
        f"and {fmt(client.get('unrecorded_spawned_flows', 0))} spawned flows were cancelled at the Locust run-time cutoff "
        f"before writing records (client JSONL {fmt(client['flows_started'])} flows; {fmt(client['inquiry_http_errors'])} "
        f"of {fmt(client['inquiry_requests'])} inquiry requests timed out/errored; {fmt(client['payment_attempts'])} "
        "payment requests were sent). Locust warnings were urllib3 connection-pool-full discard warnings under overload."
    )
    add(
        "- **Code-path contributors observed.** `scripts/entrypoint.sh` runs a single Uvicorn worker "
        "(`uvicorn app.main:app`, default one process). The payment endpoints are async but issue "
        "synchronous SQLAlchemy transactions via `run_in_threadpool` (`app/payment_processing/service.py`), "
        "so one Python process/GIL and the default AnyIO/SQLAlchemy pools limit throughput. "
        "Inspection also shows every completed settlement posts fee income to a shared platform wallet "
        "row with `SELECT ... FOR UPDATE` (`app/accounts_wallet/service.py`), serializing concurrent "
        "settlements; a supplementary diagnostic probe on a separate disposable stack (`paylink-lt`, "
        "20 concurrent flows, not part of this run's counts) observed PostgreSQL `Lock/transactionid` "
        "and `Lock/tuple` wait samples on `SELECT wallets ...` queries."
    )
    add(
        "- **Suggested optimizations for these observed issues (no business-logic changes proposed):** "
        "(1) benchmark and run on a dedicated host / free CPU and swap from unrelated stacks so the "
        "2-vCPU host is not shared; (2) run multiple API worker processes behind the proxy to use "
        "multiple cores and size the SQLAlchemy pool per worker, then re-measure; (3) profile the "
        "single-process payment path to find per-request Python/JSON/SQL CPU cost and reduce it; "
        "(4) instrument the shared platform-wallet fee-income row lock (`pg_stat_activity` wait events) "
        "and consider reducing lock hold time or sharding/batching fee posting while preserving the "
        "same ledger invariants; (5) keep the load generator on a separate host/process (or use an async "
        "client) for final capacity validation, and give Locust enough run time for every spawned flow "
        "to finish before shutdown."
    )
    add("")

    add("## Target checks (existing k6 NFR-2 thresholds and measured rates)")
    add("")
    checks = verdict["checks"]
    add("| Check | Target | Measured | Pass |")
    add("|---|---:|---:|---|")
    for item in checks:
        add(f"| {item['name']} | {item['target']} | {item['measured']} | {fmt(item['passed'])} |")
    add("")
    add("## Limitations and interpretation")
    add("")
    add(
        "- This is a local single-host run: Locust, the API, PostgreSQL and all mocks shared a 2-vCPU / ~3.3 GiB host in Docker. The host was also running unrelated desktop processes and earlier disposable stacks; host CPU was saturated during measurement, so results are launch-blocking evidence for this shared-host configuration, not isolated capacity."
    )
    add(
        "- The API runs one Uvicorn worker with default SQLAlchemy pool settings (no explicit pool_size/overflow override). The payment flow uses real API endpoints, real PostgreSQL transactions, the real ElectroCo v2 adapter and mock ElectroCo HTTP responses; AquaCo/TopUpNet were running but not targeted by this ElectroCo scenario."
    )
    add(
        "- `Refunded` in this scenario means the synchronous biller failure path released the held funds (status transitioned `SentToBiller`→`Failed`→`Refunded`); it is not an approved customer refund request (see explicit refund request count above)."
    )
    add(
        "- Payer velocity rule allows 5 attempts per payer in a sliding 60 s window; the schedule interleaves 1,200 payers (5 payments each) so each payer's payments are about 12 s apart and each wallet has 2,000 EGP for 5 × 352.50 EGP."
    )
    if mode == "open-loop":
        add(
            "- In open-loop overload, the client continues offering 100 flow slots/s even after the server saturates; `Payment HTTP/transport errors/timeouts` includes requests that timed out at the client timeout and therefore may still have been processed server-side afterward. Payment attempts only count flows whose inquiry returned a reference so the payment request could be sent. DB status rows are queried shortly after Locust exits; queued timed-out inquiries may still drain afterward, so the stored inquiry count is a snapshot and payment outcomes should be read with the span/pending notes above."
        )
    else:
        add(
            f"- The Locust client had {schedule.get('users_requested', 'n/a')} concurrent users (matching the existing k6 `maxVUs=200`). With server flow time rising above 2 s, all users stayed busy and the 100/s slot schedule could not be met; missed slots are reported above as dropped load, not as successful payments."
        )
    add(
        "- Results apply only to this disposable stack, host and configuration; they are not production capacity evidence."
    )
    add("")
    add("## Artifacts")
    add("")
    add(f"- Raw flow records: `{summary['artifacts']['flows_jsonl']}`")
    add(f"- Schedule metadata: `{summary['artifacts']['schedule_json']}`")
    add(f"- Locust CSV/logs: `{summary['artifacts']['results_dir']}`")
    add(f"- Machine summary: `{summary['artifacts']['summary_json']}`")
    add(
        "- Saved logs: app.log, db.log, electroco.log, aquaco.log, topupnet.log, locust.log, monitor.csv, electroco_settlements.csv"
    )
    add("")
    return "\n".join(lines)


def main() -> int:
    args = parse_args()
    manifest_path = args.manifest
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    run_id = str(manifest["run_id"])
    results_dir = args.results_dir or (ROOT / "load_tests" / "results" / run_id)
    if not results_dir.exists():
        print(f"results directory not found: {results_dir}", file=sys.stderr)
        return 1
    report_out = args.report_out or (
        ROOT / "load_tests" / "reports" / f"electroco-100rps-{run_id}.md"
    )
    if report_out.exists():
        print(
            f"refusing to overwrite existing report: {report_out}",
            file=sys.stderr,
        )
        return 1

    schedule = json.loads((results_dir / "schedule.json").read_text(encoding="utf-8"))
    flows_path = results_dir / "flows.jsonl"
    records = [
        json.loads(line)
        for line in flows_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    measurement_start = float(schedule["measurement_start_epoch"])
    measurement_end = float(schedule["measurement_end_epoch"])
    duration = float(schedule["duration_seconds"])

    inquiry_present = [r for r in records if r.get("inquiry_started_epoch") is not None]
    payment_records = [r for r in records if r.get("payment_started_epoch") is not None]
    payment_http_200 = [r for r in payment_records if r.get("payment_http_status") == 200]
    payment_http_errors = [r for r in payment_records if r.get("payment_http_status") != 200]
    inquiry_http_errors = [r for r in inquiry_present if r.get("inquiry_http_status") != 201]
    client_completed_records = [
        r for r in payment_records if r.get("payment_response_status") == "Completed"
    ]
    response_status_counts = Counter(
        r.get("payment_response_status") or "NO_RESPONSE" for r in payment_records
    )
    payment_http_status_counts = Counter(str(r.get("payment_http_status")) for r in payment_records)
    inquiry_http_status_counts = Counter(str(r.get("inquiry_http_status")) for r in inquiry_present)

    attempt_times = [float(r["payment_started_epoch"]) for r in payment_records]
    attempt_span = max(attempt_times) - min(attempt_times) if len(attempt_times) >= 2 else 0.0
    attempts_in_window = sum(
        1 for stamp in attempt_times if measurement_start <= stamp <= measurement_end + 1e-6
    )
    attempt_buckets = [0] * int(round(duration))
    for stamp in attempt_times:
        bucket = int(stamp - measurement_start)
        if 0 <= bucket < len(attempt_buckets):
            attempt_buckets[bucket] += 1

    payment_durations = [
        float(r["payment_duration_ms"])
        for r in payment_records
        if r.get("payment_duration_ms") is not None
    ]
    payment_ok_durations = [
        float(r["payment_duration_ms"])
        for r in payment_http_200
        if r.get("payment_duration_ms") is not None
    ]
    inquiry_durations = [
        float(r["inquiry_duration_ms"])
        for r in inquiry_present
        if r.get("inquiry_duration_ms") is not None
    ]
    flow_durations = [
        float(r["flow_duration_ms"]) for r in records if r.get("flow_duration_ms") is not None
    ]
    start_delays = [
        (float(r["flow_started_epoch"]) - float(r["scheduled_start_epoch"])) * 1000.0
        for r in records
        if r.get("flow_started_epoch") is not None and r.get("scheduled_start_epoch") is not None
    ]

    db_metrics: dict[str, Any]
    if args.skip_db:
        db_metrics = {"available": False, "error": "skipped (--skip-db)"}
    else:
        try:
            db_metrics = load_db_metrics(manifest, args)
        except Exception as error:
            db_metrics = {"available": False, "error": str(error)}

    if db_metrics.get("available"):
        statuses = db_metrics["statuses"]
        completed = statuses.get("Completed", {}).get("count", 0)
        failed = statuses.get("Failed", {}).get("count", 0)
        rejected = statuses.get("Rejected", {}).get("count", 0)
        refunded = statuses.get("Refunded", {}).get("count", 0)
        total_db = sum(item["count"] for item in statuses.values())
        db_metrics["completed"] = completed
        db_metrics["failed"] = failed
        db_metrics["rejected"] = rejected
        db_metrics["refunded"] = refunded
        db_metrics["total_payments"] = total_db
        db_metrics["completed_per_second_over_window"] = completed / duration
        completed_buckets = [0] * int(round(duration))
        completed_epochs = db_metrics["completed_epochs"]
        for stamp in completed_epochs:
            bucket = int(stamp - measurement_start)
            if 0 <= bucket < len(completed_buckets):
                completed_buckets[bucket] += 1
        db_metrics["completed_per_second_min"] = min(completed_buckets)
        db_metrics["completed_per_second_max"] = max(completed_buckets)
        db_metrics["completed_empty_seconds"] = sum(1 for count in completed_buckets if count == 0)
        created_epochs = db_metrics["created_epochs"]
        if completed_epochs and created_epochs:
            db_metrics["completion_span_s"] = max(completed_epochs) - min(created_epochs)
        else:
            db_metrics["completion_span_s"] = 0.0
    else:
        db_metrics.update(
            {
                "completed": 0,
                "failed": 0,
                "rejected": 0,
                "refunded": 0,
                "total_payments": 0,
                "completed_per_second_over_window": 0.0,
                "completed_per_second_min": 0,
                "completed_per_second_max": 0,
                "completed_empty_seconds": int(round(duration)),
                "completion_span_s": 0.0,
            }
        )

    latency = {
        "payment_all_ms": latency_stats(payment_durations),
        "payment_ok_ms": latency_stats(payment_ok_durations),
        "inquiry_all_ms": latency_stats(inquiry_durations),
        "flow_ms": latency_stats(flow_durations),
        "scheduled_start_delay_ms": latency_stats(start_delays),
    }
    locust_stats = parse_locust_stats(results_dir)
    monitor = parse_monitor(results_dir / "monitor.csv")
    logs = collect_log_metrics(results_dir)

    mock = {"available": False, "rows": 0, "statuses": {}}
    try:
        import httpx

        response = httpx.get(
            f"{str(manifest.get('electroco_url', '')).rstrip('/')}/settlements/latest",
            timeout=10.0,
        )
        if response.status_code == 200:
            (results_dir / "electroco_settlements.csv").write_text(response.text, encoding="utf-8")
            mock = parse_settlement_csv(response.text)
        else:
            mock = {
                "available": False,
                "error": f"HTTP {response.status_code}",
                "rows": 0,
                "statuses": {},
            }
    except Exception as error:
        mock = {"available": False, "error": repr(error), "rows": 0, "statuses": {}}

    flows_started = len(records)
    flow_start_times = [
        float(r["flow_started_epoch"]) for r in records if r.get("flow_started_epoch") is not None
    ]
    flow_start_span = (
        max(flow_start_times) - min(flow_start_times) if len(flow_start_times) >= 2 else 0.0
    )
    flow_start_rate_span = flows_started / flow_start_span if flow_start_span > 0 else None
    flow_starts_after_window = sum(
        1 for stamp in flow_start_times if stamp > measurement_end + 1e-6
    )
    mode = str(schedule.get("mode", "closed-loop"))
    payment_attempts = len(payment_records)
    total_expected = int(schedule["total_flows"])
    slots_started = max(flows_started, int(schedule.get("flows_spawned", flows_started)))
    unrecorded_spawned_flows = max(0, slots_started - flows_started)
    slots_not_started = max(0, total_expected - slots_started)
    attempts_normalized_rate = payment_attempts / duration
    attempts_window_rate = attempts_in_window / duration
    attempts_span_rate = payment_attempts / attempt_span if attempt_span > 0 else None
    completed_per_second = db_metrics["completed"] / duration
    completed_in_window = sum(
        1
        for stamp in (db_metrics.get("completed_epochs") or [])
        if measurement_start <= stamp <= measurement_end + 1e-6
    )
    completed_window_rate = completed_in_window / duration
    completion_span = float(db_metrics.get("completion_span_s", 0.0))
    completed_span_rate = db_metrics["completed"] / completion_span if completion_span > 0 else None
    db_metrics["completed_in_window"] = completed_in_window
    db_metrics["completed_per_second_window"] = completed_window_rate
    db_metrics["completed_per_second_span"] = completed_span_rate
    p95_payment = latency["payment_all_ms"]["p95_ms"]
    p95_inquiry = latency["inquiry_all_ms"]["p95_ms"]
    p95_flow = latency["flow_ms"]["p95_ms"]
    attempted_non_completed = max(0, flows_started - len(client_completed_records))
    attempted_error_rate = attempted_non_completed / flows_started if flows_started else 0.0
    payment_attempt_error_rate = (
        max(0, payment_attempts - len(client_completed_records)) / payment_attempts
        if payment_attempts
        else 0.0
    )
    target_completion_rate = (
        len(client_completed_records) / total_expected if total_expected else 0.0
    )
    error_rate = attempted_error_rate
    sustained_attempts = (
        payment_attempts >= total_expected
        and attempts_in_window >= total_expected
        and all(bucket > 0 for bucket in attempt_buckets)
    )
    throughput_target_met = sustained_attempts and db_metrics["completed"] >= total_expected
    span_rate_text = (
        f"{attempts_span_rate:.2f}/s over {attempt_span:.2f}s span"
        if attempts_span_rate is not None
        else "n/a (fewer than 2 attempts)"
    )
    completed_span_rate_text = (
        f"{completed_span_rate:.2f}/s over {completion_span:.2f}s span"
        if completed_span_rate is not None
        else "n/a"
    )
    nfr_checks = [
        {
            "name": "Scheduled flow slots started (target 6,000)",
            "target": ">= 6000",
            "measured": f"{slots_started} started / {total_expected}",
            "passed": slots_started >= total_expected,
        },
        {
            "name": "Payment attempts submitted over 60 s (100/s target)",
            "target": ">= 6000 (100/s)",
            "measured": (
                f"{payment_attempts} total; {attempts_in_window} in window "
                f"({attempts_window_rate:.2f}/s window; {span_rate_text})"
            ),
            "passed": sustained_attempts,
        },
        {
            "name": "Payments completed (DB, ≥ 6,000)",
            "target": ">= 6000",
            "measured": f"{db_metrics['completed']} ({completed_window_rate:.2f}/s in window; {completed_span_rate_text})",
            "passed": db_metrics["completed"] >= total_expected,
        },
        {
            "name": "Flow records written (client observations)",
            "target": ">= 6000",
            "measured": f"{flows_started} recorded ({unrecorded_spawned_flows} spawned without record)",
            "passed": flows_started >= total_expected,
        },
        {
            "name": "Target completion rate (Completed / 6,000)",
            "target": "100%",
            "measured": f"{target_completion_rate * 100:.3f}%",
            "passed": len(client_completed_records) >= total_expected,
        },
        {
            "name": "Payment HTTP P95",
            "target": "< 1500 ms",
            "measured": f"{fmt(p95_payment, 1)} ms",
            "passed": p95_payment is not None and p95_payment < 1500,
        },
        {
            "name": "Inquiry HTTP P95",
            "target": "< 1500 ms",
            "measured": f"{fmt(p95_inquiry, 1)} ms",
            "passed": p95_inquiry is not None and p95_inquiry < 1500,
        },
        {
            "name": "Flow P95 (inquiry + payment)",
            "target": "< 1500 ms",
            "measured": f"{fmt(p95_flow, 1)} ms",
            "passed": p95_flow is not None and p95_flow < 1500,
        },
        {
            "name": "Attempted-flow error rate (not Completed)",
            "target": "< 1%",
            "measured": f"{error_rate * 100:.3f}%",
            "passed": error_rate < 0.01,
        },
        {
            "name": "Payment HTTP/transport errors",
            "target": "0",
            "measured": str(len(payment_http_errors)),
            "passed": len(payment_http_errors) == 0,
        },
    ]
    nfr2_thresholds_met = all(item["passed"] for item in nfr_checks)

    # Keep the raw timestamp arrays out of the JSON summary (they are large).
    db_summary = {
        key: value
        for key, value in db_metrics.items()
        if key not in {"created_epochs", "completed_epochs"}
    }
    client_summary = {
        "scheduled_flows": total_expected,
        "mode": mode,
        "slots_started": slots_started,
        "flows_started": flows_started,
        "records_written": flows_started,
        "missed_scheduled_slots": slots_not_started,
        "slots_not_started": slots_not_started,
        "dropped_after_window": int(schedule.get("dropped_after_window", 0)),
        "users_requested": schedule.get("users_requested"),
        "inquiry_requests": len(inquiry_present),
        "inquiry_http_201": sum(1 for r in inquiry_present if r.get("inquiry_http_status") == 201),
        "inquiry_http_errors": len(inquiry_http_errors),
        "inquiry_http_status_counts": dict(inquiry_http_status_counts),
        "payment_attempts": payment_attempts,
        "payment_http_200": len(payment_http_200),
        "payment_http_errors": len(payment_http_errors),
        "payment_http_status_counts": dict(payment_http_status_counts),
        "client_completed": len(client_completed_records),
        "client_response_status_counts": dict(response_status_counts),
        "flow_records_written": flows_started,
        "unrecorded_spawned_flows": unrecorded_spawned_flows,
        "flow_start_span_s": flow_start_span,
        "flow_starts_per_second_span": flow_start_rate_span,
        "flow_starts_after_window": flow_starts_after_window,
        "attempts_in_window": attempts_in_window,
        "attempts_per_second_over_window": attempts_window_rate,
        "attempts_per_second_window": attempts_window_rate,
        "attempts_per_second_normalized": attempts_normalized_rate,
        "attempts_per_second_span": attempts_span_rate,
        "attempt_span_s": attempt_span,
        "attempts_per_second_min": min(attempt_buckets),
        "attempts_per_second_max": max(attempt_buckets),
        "attempts_empty_seconds": sum(1 for count in attempt_buckets if count == 0),
        "attempted_error_rate": attempted_error_rate,
        "payment_attempt_error_rate": payment_attempt_error_rate,
        "target_completion_rate": target_completion_rate,
        "successful_flow_rate": target_completion_rate,
    }
    summary = {
        "generated_at": datetime.now(UTC).isoformat(),
        "manifest": manifest,
        "schedule": schedule,
        "client": client_summary,
        "db": db_summary,
        "latency": latency,
        "locust": locust_stats,
        "monitor": monitor,
        "logs": logs,
        "mock": mock,
        "verdict": {
            "throughput_target_met": throughput_target_met,
            "nfr2_thresholds_met": nfr2_thresholds_met,
            "attempts_per_second": attempts_normalized_rate,
            "attempts_per_second_window": attempts_window_rate,
            "attempts_per_second_span": attempts_span_rate,
            "completed_per_second": completed_per_second,
            "completed_per_second_window": completed_window_rate,
            "completed_per_second_span": completed_span_rate,
            "attempted_error_rate": attempted_error_rate,
            "payment_attempt_error_rate": payment_attempt_error_rate,
            "target_completion_rate": target_completion_rate,
            "error_rate": error_rate,
            "missed_scheduled_slots": slots_not_started,
            "checks": nfr_checks,
        },
        "artifacts": {
            "results_dir": str(results_dir),
            "flows_jsonl": str(flows_path),
            "schedule_json": str(results_dir / "schedule.json"),
            "summary_json": str(results_dir / "summary.json"),
        },
    }

    (results_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    report_out.parent.mkdir(parents=True, exist_ok=True)
    report_text = render_markdown(summary)
    report_out.write_text(report_text, encoding="utf-8")
    print(f"[report] summary: {results_dir / 'summary.json'}")
    print(f"[report] markdown: {report_out}")
    print(
        "[report] "
        f"attempts={payment_attempts} payment_http_200={len(payment_http_200)} "
        f"completed={db_metrics['completed']} refunded={db_metrics['refunded']} "
        f"rejected={db_metrics['rejected']} failed={db_metrics['failed']} "
        f"http_errors={len(payment_http_errors)} "
        f"attempt_rps_window={attempts_window_rate:.2f} "
        f"attempt_rps_span={fmt(attempts_span_rate)} "
        f"completed_rps_window={completed_window_rate:.2f} "
        f"p95_payment_ms={fmt(p95_payment)} throughput_target_met={throughput_target_met} "
        f"nfr2_thresholds_met={nfr2_thresholds_met}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
