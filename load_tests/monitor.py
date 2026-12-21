#!/usr/bin/env python3
"""Sample container/host/PostgreSQL/Locust usage during a load-test run."""

from __future__ import annotations

import argparse
import csv
import os
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path

DEFAULT_CONTAINERS = [
    ("app", "paylink-lt-app"),
    ("db", "paylink-lt-db"),
    ("electroco", "paylink-lt-electroco"),
    ("aquaco", "paylink-lt-aquaco"),
    ("topupnet", "paylink-lt-topupnet"),
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--stop-file", type=Path, required=True)
    parser.add_argument("--pid-file", type=Path, default=None)
    parser.add_argument("--interval", type=float, default=2.0)
    parser.add_argument("--max-seconds", type=float, default=150.0)
    parser.add_argument(
        "--prefix",
        default=os.environ.get("PAYLINK_LT_PREFIX", "paylink-lt"),
        help="container name prefix for the default app/db/mock container set",
    )
    parser.add_argument("--db-container", default=None)
    parser.add_argument("--db-user", default="paylink_lt")
    parser.add_argument("--db-name", default="paylink_lt")
    parser.add_argument(
        "--container",
        action="append",
        default=None,
        help="key=container_name; repeatable (defaults to the disposable stack containers)",
    )
    return parser.parse_args()


def parse_mem_mib(raw: str) -> float | None:
    value = raw.strip()
    if not value or value == "--":
        return None
    units = (
        ("GiB", 1024.0),
        ("MiB", 1.0),
        ("KiB", 1.0 / 1024.0),
        ("GB", 1000.0),
        ("MB", 1.0),
        ("kB", 1.0 / 1000.0),
        ("B", 1.0 / (1024.0 * 1024.0)),
    )
    for suffix, factor in units:
        if value.endswith(suffix):
            return float(value[: -len(suffix)]) * factor
    return None


def parse_percent(raw: str) -> float | None:
    value = raw.strip().rstrip("%")
    if not value or value == "--":
        return None
    return float(value)


def read_cpu_times() -> tuple[int, int] | None:
    try:
        line = Path("/proc/stat").read_text(encoding="utf-8").splitlines()[0]
    except OSError:
        return None
    fields = [int(part) for part in line.split()[1:]]
    total = sum(fields)
    idle = fields[3] + (fields[4] if len(fields) > 4 else 0)
    return total, idle


def read_mem_available_mb() -> tuple[float | None, float | None]:
    values: dict[str, float] = {}
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0] in {"MemTotal:", "MemAvailable:"}:
                values[parts[0]] = float(parts[1]) / 1024.0
    except OSError:
        pass
    return values.get("MemTotal:"), values.get("MemAvailable:")


def read_load1() -> float | None:
    try:
        return float(Path("/proc/loadavg").read_text(encoding="utf-8").split()[0])
    except (OSError, ValueError, IndexError):
        return None


def read_proc_cpu_rss(pid: int) -> tuple[int | None, float | None]:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        rparen = stat.rfind(")")
        fields = stat[rparen + 2 :].split()
        utime = int(fields[11])
        stime = int(fields[12])
        statm = Path(f"/proc/{pid}/statm").read_text(encoding="utf-8").split()
        resident_pages = int(statm[1])
        rss_mb = resident_pages * os.sysconf("SC_PAGE_SIZE") / (1024.0 * 1024.0)
        return utime + stime, rss_mb
    except (OSError, ValueError, IndexError):
        return None, None


def sample_docker_stats(containers: list[tuple[str, str]]) -> dict[str, tuple[float | None, float | None]]:
    names = [name for _key, name in containers]
    result: dict[str, tuple[float | None, float | None]] = {
        key: (None, None) for key, _name in containers
    }
    try:
        completed = subprocess.run(
            ["docker", "stats", "--no-stream", "--format", "{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}", *names],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return result
    if completed.returncode != 0:
        return result
    by_name = {name.lstrip("/"): key for key, name in containers}
    for line in completed.stdout.splitlines():
        parts = line.split("|")
        if len(parts) != 3:
            continue
        key = by_name.get(parts[0].lstrip("/"))
        if key is None:
            continue
        mem_token = parts[2].split("/")[0].strip()
        result[key] = (parse_percent(parts[1]), parse_mem_mib(mem_token))
    return result


def sample_pg(args: argparse.Namespace) -> tuple[int | None, int | None]:
    query = (
        "SELECT count(*) || '|' || "
        "count(*) FILTER (WHERE state = 'active') "
        "FROM pg_stat_activity WHERE datname = current_database();"
    )
    try:
        completed = subprocess.run(
            [
                "docker",
                "exec",
                args.db_container,
                "psql",
                "-U",
                args.db_user,
                "-d",
                args.db_name,
                "-At",
                "-c",
                query,
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None, None
    if completed.returncode != 0:
        return None, None
    parts = completed.stdout.strip().split("|")
    if len(parts) != 2:
        return None, None
    try:
        return int(parts[0]), int(parts[1])
    except ValueError:
        return None, None


def main() -> int:
    args = parse_args()
    args.prefix = os.environ.get("PAYLINK_LT_PREFIX", "paylink-lt")
    if args.db_container is None:
        args.db_container = f"{args.prefix}-db"
    if args.container:
        containers = []
        for item in args.container:
            if "=" not in item:
                raise SystemExit(f"invalid --container {item!r}; expected key=container_name")
            key, name = item.split("=", 1)
            containers.append((key.strip(), name.strip()))
    else:
        containers = [
            ("app", f"{args.prefix}-app"),
            ("db", args.db_container),
            ("electroco", f"{args.prefix}-electroco"),
            ("aquaco", f"{args.prefix}-aquaco"),
            ("topupnet", f"{args.prefix}-topupnet"),
        ]
    keys = [key for key, _name in containers]
    columns = [
        "timestamp_epoch",
        "iso_time",
        "host_cpu_pct",
        "host_mem_total_mb",
        "host_mem_available_mb",
        "load1",
        "pg_connections",
        "pg_active_connections",
        "locust_cpu_pct",
        "locust_rss_mb",
    ]
    for key in keys:
        columns.extend([f"{key}_cpu_pct", f"{key}_mem_mb"])

    args.out.parent.mkdir(parents=True, exist_ok=True)
    clock_ticks = os.sysconf("SC_CLK_TCK")
    prev_cpu: tuple[float, int, int] | None = None
    prev_locust: tuple[int, float, int] | None = None
    started = time.monotonic()

    with args.out.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        while not args.stop_file.exists() and (time.monotonic() - started) < args.max_seconds:
            cycle_start = time.monotonic()
            now_wall = time.time()
            now_mono = time.monotonic()
            row: dict = {
                "timestamp_epoch": f"{now_wall:.6f}",
                "iso_time": datetime.fromtimestamp(now_wall, UTC).isoformat(),
            }
            cpu_times = read_cpu_times()
            host_cpu = None
            if cpu_times is not None:
                if prev_cpu is not None and cpu_times[0] > prev_cpu[1]:
                    total_delta = cpu_times[0] - prev_cpu[1]
                    idle_delta = cpu_times[1] - prev_cpu[2]
                    host_cpu = max(0.0, 100.0 * (1.0 - idle_delta / total_delta))
                prev_cpu = (now_mono, cpu_times[0], cpu_times[1])
            row["host_cpu_pct"] = "" if host_cpu is None else f"{host_cpu:.2f}"
            mem_total, mem_available = read_mem_available_mb()
            row["host_mem_total_mb"] = "" if mem_total is None else f"{mem_total:.1f}"
            row["host_mem_available_mb"] = (
                "" if mem_available is None else f"{mem_available:.1f}"
            )
            load1 = read_load1()
            row["load1"] = "" if load1 is None else f"{load1:.2f}"

            pg_total, pg_active = sample_pg(args)
            row["pg_connections"] = "" if pg_total is None else pg_total
            row["pg_active_connections"] = "" if pg_active is None else pg_active

            locust_cpu = None
            locust_rss = None
            if args.pid_file is not None and args.pid_file.exists():
                try:
                    pid = int(args.pid_file.read_text(encoding="utf-8").strip())
                except (OSError, ValueError):
                    pid = 0
                if pid > 0:
                    ticks, rss = read_proc_cpu_rss(pid)
                    if ticks is not None:
                        if prev_locust is not None and prev_locust[0] == pid:
                            elapsed = now_mono - prev_locust[2]
                            if elapsed > 0:
                                locust_cpu = max(
                                    0.0,
                                    100.0
                                    * (ticks - prev_locust[1])
                                    / clock_ticks
                                    / elapsed,
                                )
                        prev_locust = (pid, ticks, now_mono)
                        locust_rss = rss
            row["locust_cpu_pct"] = "" if locust_cpu is None else f"{locust_cpu:.2f}"
            row["locust_rss_mb"] = "" if locust_rss is None else f"{locust_rss:.1f}"

            docker_stats = sample_docker_stats(containers)
            for key in keys:
                cpu, mem = docker_stats[key]
                row[f"{key}_cpu_pct"] = "" if cpu is None else f"{cpu:.2f}"
                row[f"{key}_mem_mb"] = "" if mem is None else f"{mem:.1f}"
            writer.writerow(row)
            handle.flush()
            elapsed = time.monotonic() - cycle_start
            remaining = args.interval - elapsed
            if remaining > 0 and not args.stop_file.exists():
                time.sleep(min(remaining, 0.25))
                # sleep in short steps so the stop file is noticed promptly
                deadline = cycle_start + args.interval
                while time.monotonic() < deadline and not args.stop_file.exists():
                    time.sleep(min(0.25, max(0.0, deadline - time.monotonic())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
