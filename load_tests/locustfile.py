#!/usr/bin/env python3
"""Locust benchmark for the NFR-2 PayLink payment scenario.

Offers 100 payment flows/s for 60 s (6,000 payment attempts) using the real
``POST /api/payments/inquiries`` -> ``POST /api/payments`` sequence against an
isolated stack. Each flow uses one unique meter and one unique idempotency key.

Two pacing modes are supported:

* ``open-loop`` (default): one coordinator greenlet starts one flow per 10 ms
  slot using a shared HTTP connection pool. A slow response never prevents the
  next scheduled flow from starting, so all 6,000 slots are attempted even when
  the server saturates and starts timing out.
* ``closed-loop``: the earlier fixed-user-pool mode, where a scheduled slot can
  only be claimed by a free Locust user. Useful for comparing against k6's
  ``maxVUs=200`` behavior, but it drops slots when users are busy.

Each flow records every client-observed outcome to ``flows.jsonl``. Payment
inquiries are tracked separately and never counted as payments.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import gevent
from locust import HttpUser, User, constant, events, task

# Import requests after Locust has monkey-patched gevent (locust/__init__.py).
import requests
from requests.adapters import HTTPAdapter

ROOT = Path(__file__).resolve().parent
MANIFEST_PATH = Path(os.environ.get("LT_MANIFEST", ROOT / "data" / "manifest.json"))
if not MANIFEST_PATH.exists():
    raise RuntimeError(
        f"load-test manifest not found at {MANIFEST_PATH}; run load_tests/setup_data.py first"
    )

MANIFEST = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
PAYERS = MANIFEST["payers"]
PAYER_COUNT = int(MANIFEST["payers_count"])
PAYMENTS_PER_PAYER = int(MANIFEST["payments_per_payer"])
MANIFEST_FLOWS = int(MANIFEST["total_payments"])
if len(PAYERS) != PAYER_COUNT or PAYER_COUNT * PAYMENTS_PER_PAYER != MANIFEST_FLOWS:
    raise RuntimeError("manifest payer counts are inconsistent")

RUN_ID = str(MANIFEST["run_id"])
BASE_URL = str(MANIFEST["base_url"]).rstrip("/")
SERVICE_ID = str(MANIFEST["service_id"])
METER_START = int(MANIFEST["meter_start"])
PAYMENT_KEY_PREFIX = f"lt-pay-{RUN_ID}-"

MODE = os.environ.get("LT_MODE", "open-loop").strip().lower()
if MODE not in {"open-loop", "closed-loop"}:
    raise RuntimeError(f"LT_MODE must be open-loop or closed-loop, got {MODE!r}")

RATE = float(os.environ.get("LT_RATE", "100"))
DURATION = float(os.environ.get("LT_DURATION", "60"))
START_DELAY = float(os.environ.get("LT_START_DELAY", "3"))
USERS_REQUESTED = int(os.environ.get("LT_USERS", "1" if MODE == "open-loop" else str(int(RATE))))
# Optional overrides exist only for short smoke tests; the benchmark uses the manifest total.
TOTAL_FLOWS = int(os.environ.get("LT_FLOWS", str(MANIFEST_FLOWS)))
INDEX_OFFSET = int(os.environ.get("LT_INDEX_OFFSET", "0"))
READ_TIMEOUT_S = float(os.environ.get("LT_READ_TIMEOUT", "15"))
CONNECT_TIMEOUT_S = float(os.environ.get("LT_CONNECT_TIMEOUT", "5"))
REQUEST_TIMEOUT = (CONNECT_TIMEOUT_S, READ_TIMEOUT_S)
POOL_MAXSIZE = int(os.environ.get("LT_POOL_MAXSIZE", "2000"))
RESULTS_DIR = Path(os.environ.get("LT_RESULTS_DIR", str(ROOT / "results" / RUN_ID)))

_clock: dict[str, Any] = {
    "t0_mono": None,
    "t0_wall": None,
    "window_end_mono": None,
    "next_index": 0,
    "records_file": None,
    "started_records": 0,
    "flows_spawned": 0,
    "dropped_after_window": 0,
    "scheduler_started": False,
}


def _record_template(
    local_index: int,
    *,
    index: int,
    payer_index: int,
    payment_index: int,
    meter_number: str,
    payment_key: str,
    scheduled_epoch: float,
) -> dict[str, Any]:
    return {
        "flow_index": index,
        "scheduled_slot_index": local_index,
        "payer_index": payer_index,
        "payment_index": payment_index,
        "meter_number": meter_number,
        "payment_idempotency_key": payment_key,
        "scheduled_start_epoch": scheduled_epoch,
        "flow_started_epoch": time.time(),
        "inquiry_started_epoch": None,
        "inquiry_ended_epoch": None,
        "inquiry_http_status": None,
        "inquiry_duration_ms": None,
        "inquiry_reference": None,
        "inquiry_error": None,
        "payment_started_epoch": None,
        "payment_ended_epoch": None,
        "payment_http_status": None,
        "payment_duration_ms": None,
        "payment_response_status": None,
        "payment_reason": None,
        "payment_biller_code": None,
        "payment_reference": None,
        "payment_error": None,
        "flow_ended_epoch": None,
        "flow_duration_ms": None,
    }


def _flow_identity(local_index: int) -> tuple[int, int, int, str, str, float]:
    index = INDEX_OFFSET + local_index
    payer_index = index % PAYER_COUNT
    payment_index = index // PAYER_COUNT
    if payment_index >= PAYMENTS_PER_PAYER:
        raise RuntimeError(
            f"flow index {index} exceeds manifest capacity "
            f"({PAYER_COUNT} payers x {PAYMENTS_PER_PAYER} payments)"
        )
    meter_number = f"{METER_START + payer_index * PAYMENTS_PER_PAYER + payment_index:08d}"
    payment_key = f"{PAYMENT_KEY_PREFIX}{index:06d}"
    scheduled_epoch = _clock["t0_wall"] + local_index / RATE
    return index, payer_index, payment_index, meter_number, payment_key, scheduled_epoch


def _write_record(record: dict[str, Any]) -> None:
    handle = _clock["records_file"]
    if handle is None:
        return
    handle.write(json.dumps(record, separators=(",", ":")) + "\n")
    handle.flush()


def _snippet(body: object, limit: int = 300) -> str:
    text = body if isinstance(body, str) else repr(body)
    return text[:limit]


def _fire_event(
    environment: Any,
    *,
    request_type: str,
    name: str,
    url: str,
    start_epoch: float,
    duration_ms: float,
    response: Any = None,
    exception: BaseException | None = None,
) -> None:
    if environment is None:
        return
    environment.events.request.fire(
        request_type=request_type,
        name=name,
        response_time=duration_ms,
        response_length=len(response.content) if response is not None else 0,
        exception=exception,
        context={},
        start_time=start_epoch,
        url=url,
        response=response,
    )


def _execute_flow(
    local_index: int,
    *,
    session: requests.Session | None,
    environment: Any = None,
    locust_client: Any = None,
) -> None:
    """Execute one inquiry -> payment flow and write its JSONL record."""
    index, payer_index, payment_index, meter_number, payment_key, scheduled_epoch = (
        _flow_identity(local_index)
    )
    payer = PAYERS[payer_index]
    auth_headers = {"Authorization": f"Bearer {payer['token']}"}
    record = _record_template(
        local_index,
        index=index,
        payer_index=payer_index,
        payment_index=payment_index,
        meter_number=meter_number,
        payment_key=payment_key,
        scheduled_epoch=scheduled_epoch,
    )
    flow_start_mono = time.monotonic()

    inquiry_url = f"{BASE_URL}/api/payments/inquiries"
    inquiry_headers = auth_headers
    inquiry_payload = {
        "service_id": SERVICE_ID,
        "fields": {"meter_number": meter_number},
    }
    inquiry_body: dict[str, Any] | None = None
    inquiry_start_epoch = time.time()
    inquiry_started_mono = time.monotonic()
    record["inquiry_started_epoch"] = inquiry_start_epoch
    inquiry_response = None
    inquiry_exception: BaseException | None = None

    if locust_client is not None:
        try:
            with locust_client.post(
                "/api/payments/inquiries",
                json=inquiry_payload,
                headers=inquiry_headers,
                name="POST /api/payments/inquiries",
                catch_response=True,
                timeout=REQUEST_TIMEOUT,
            ) as response:
                inquiry_response = response
                record["inquiry_ended_epoch"] = time.time()
                record["inquiry_duration_ms"] = (
                    time.monotonic() - inquiry_started_mono
                ) * 1000.0
                record["inquiry_http_status"] = response.status_code
                if response.status_code == 0:
                    error = getattr(response, "error", None)
                    response.failure(f"inquiry transport error: {error!r}")
                    record["inquiry_error"] = f"transport: {error!r}"
                elif response.status_code != 201:
                    response.failure(f"inquiry HTTP {response.status_code}")
                    record["inquiry_error"] = (
                        f"http {response.status_code}: {_snippet(response.text)}"
                    )
                else:
                    try:
                        parsed = response.json()
                        reference = parsed["reference"]
                        if not isinstance(reference, str) or not reference:
                            raise ValueError("empty inquiry reference")
                        record["inquiry_reference"] = reference
                        inquiry_body = parsed
                        response.success()
                    except Exception as error:  # malformed response body
                        response.failure(f"invalid inquiry JSON: {error!r}")
                        record["inquiry_error"] = f"json: {error!r}"
                        inquiry_body = None
        except Exception as error:  # defensive; Locust normally captures transport errors
            inquiry_exception = error
            record["inquiry_error"] = f"exception: {error!r}"
            if record["inquiry_ended_epoch"] is None:
                record["inquiry_ended_epoch"] = time.time()
                record["inquiry_duration_ms"] = (
                    time.monotonic() - inquiry_started_mono
                ) * 1000.0
            inquiry_body = None
    else:
        assert session is not None
        try:
            response = session.post(
                inquiry_url,
                json=inquiry_payload,
                headers=inquiry_headers,
                timeout=REQUEST_TIMEOUT,
            )
            inquiry_response = response
            record["inquiry_ended_epoch"] = time.time()
            record["inquiry_duration_ms"] = (
                time.monotonic() - inquiry_started_mono
            ) * 1000.0
            record["inquiry_http_status"] = response.status_code
            if response.status_code != 201:
                record["inquiry_error"] = (
                    f"http {response.status_code}: {_snippet(response.text)}"
                )
                if response.status_code >= 400:
                    inquiry_exception = RuntimeError(f"HTTP {response.status_code}")
            else:
                parsed = response.json()
                reference = parsed.get("reference")
                if not isinstance(reference, str) or not reference:
                    raise ValueError("empty inquiry reference")
                record["inquiry_reference"] = reference
                inquiry_body = parsed
        except requests.RequestException as error:
            inquiry_exception = error
            record["inquiry_http_status"] = 0
            record["inquiry_error"] = f"transport: {error!r}"
            if record["inquiry_ended_epoch"] is None:
                record["inquiry_ended_epoch"] = time.time()
                record["inquiry_duration_ms"] = (
                    time.monotonic() - inquiry_started_mono
                ) * 1000.0
        except Exception as error:
            inquiry_exception = error
            record["inquiry_error"] = f"json: {error!r}"
            if record["inquiry_ended_epoch"] is None:
                record["inquiry_ended_epoch"] = time.time()
                record["inquiry_duration_ms"] = (
                    time.monotonic() - inquiry_started_mono
                ) * 1000.0
        if session is not None:
            pass  # session is shared; do not close it per flow
        _fire_event(
            environment,
            request_type="POST",
            name="POST /api/payments/inquiries",
            url=inquiry_url,
            start_epoch=inquiry_start_epoch,
            duration_ms=record["inquiry_duration_ms"] or 0.0,
            response=inquiry_response,
            exception=inquiry_exception,
        )

    # In the HttpSession branch, fire the Locust event only for status-0 or other
    # cases where Locust did not already record through the HttpSession.
    if locust_client is not None and inquiry_response is None:
        _fire_event(
            environment,
            request_type="POST",
            name="POST /api/payments/inquiries",
            url=inquiry_url,
            start_epoch=inquiry_start_epoch,
            duration_ms=record["inquiry_duration_ms"] or 0.0,
            exception=inquiry_exception or RuntimeError(
                record["inquiry_error"] or "inquiry failed"
            ),
        )

    if inquiry_body is not None and record["inquiry_reference"] is not None:
        payment_url = f"{BASE_URL}/api/payments"
        payment_headers = {
            **auth_headers,
            "Idempotency-Key": payment_key,
        }
        payment_payload = {"inquiry_reference": record["inquiry_reference"]}
        payment_start_epoch = time.time()
        payment_started_mono = time.monotonic()
        record["payment_started_epoch"] = payment_start_epoch
        payment_response = None
        payment_exception: BaseException | None = None
        if locust_client is not None:
            try:
                with locust_client.post(
                    "/api/payments",
                    json=payment_payload,
                    headers=payment_headers,
                    name="POST /api/payments",
                    catch_response=True,
                    timeout=REQUEST_TIMEOUT,
                ) as response:
                    payment_response = response
                    record["payment_ended_epoch"] = time.time()
                    record["payment_duration_ms"] = (
                        time.monotonic() - payment_started_mono
                    ) * 1000.0
                    record["payment_http_status"] = response.status_code
                    if response.status_code == 0:
                        error = getattr(response, "error", None)
                        response.failure(f"payment transport error: {error!r}")
                        record["payment_error"] = f"transport: {error!r}"
                    elif response.status_code != 200:
                        response.failure(f"payment HTTP {response.status_code}")
                        record["payment_error"] = (
                            f"http {response.status_code}: {_snippet(response.text)}"
                        )
                    else:
                        try:
                            payment_body = response.json()
                            record["payment_response_status"] = payment_body.get("status")
                            record["payment_reason"] = payment_body.get("reason")
                            record["payment_biller_code"] = payment_body.get("biller_code")
                            record["payment_reference"] = payment_body.get("reference")
                            response.success()
                        except Exception as error:
                            response.failure(f"invalid payment JSON: {error!r}")
                            record["payment_error"] = f"json: {error!r}"
            except Exception as error:
                payment_exception = error
                record["payment_error"] = f"exception: {error!r}"
                if record["payment_ended_epoch"] is None:
                    record["payment_ended_epoch"] = time.time()
                    record["payment_duration_ms"] = (
                        time.monotonic() - payment_started_mono
                    ) * 1000.0
        else:
            assert session is not None
            try:
                response = session.post(
                    payment_url,
                    json=payment_payload,
                    headers=payment_headers,
                    timeout=REQUEST_TIMEOUT,
                )
                payment_response = response
                record["payment_ended_epoch"] = time.time()
                record["payment_duration_ms"] = (
                    time.monotonic() - payment_started_mono
                ) * 1000.0
                record["payment_http_status"] = response.status_code
                if response.status_code != 200:
                    record["payment_error"] = (
                        f"http {response.status_code}: {_snippet(response.text)}"
                    )
                    if response.status_code >= 400:
                        payment_exception = RuntimeError(f"HTTP {response.status_code}")
                else:
                    payment_body = response.json()
                    record["payment_response_status"] = payment_body.get("status")
                    record["payment_reason"] = payment_body.get("reason")
                    record["payment_biller_code"] = payment_body.get("biller_code")
                    record["payment_reference"] = payment_body.get("reference")
            except requests.RequestException as error:
                payment_exception = error
                record["payment_http_status"] = 0
                record["payment_error"] = f"transport: {error!r}"
                if record["payment_ended_epoch"] is None:
                    record["payment_ended_epoch"] = time.time()
                    record["payment_duration_ms"] = (
                        time.monotonic() - payment_started_mono
                    ) * 1000.0
            except Exception as error:
                payment_exception = error
                record["payment_error"] = f"json: {error!r}"
                if record["payment_ended_epoch"] is None:
                    record["payment_ended_epoch"] = time.time()
                    record["payment_duration_ms"] = (
                        time.monotonic() - payment_started_mono
                    ) * 1000.0
            _fire_event(
                environment,
                request_type="POST",
                name="POST /api/payments",
                url=payment_url,
                start_epoch=payment_start_epoch,
                duration_ms=record["payment_duration_ms"] or 0.0,
                response=payment_response,
                exception=payment_exception,
            )
        if locust_client is not None and payment_response is None:
            _fire_event(
                environment,
                request_type="POST",
                name="POST /api/payments",
                url=payment_url,
                start_epoch=payment_start_epoch,
                duration_ms=record["payment_duration_ms"] or 0.0,
                exception=payment_exception
                or RuntimeError(record["payment_error"] or "payment failed"),
            )

    record["flow_ended_epoch"] = time.time()
    record["flow_duration_ms"] = (time.monotonic() - flow_start_mono) * 1000.0
    _clock["started_records"] += 1
    _write_record(record)


def _claim_index() -> int | None:
    """Reserve the next flow slot for closed-loop mode."""
    if _clock["t0_mono"] is None:
        return None
    if time.monotonic() >= _clock["window_end_mono"]:
        return None
    index = _clock["next_index"]
    if index >= TOTAL_FLOWS:
        return None
    _clock["next_index"] = index + 1
    return index


@events.test_start.add_listener
def _on_test_start(*_args, **_kwargs) -> None:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    now_mono = time.monotonic()
    now_wall = time.time()
    _clock["t0_mono"] = now_mono + START_DELAY
    _clock["t0_wall"] = now_wall + START_DELAY
    _clock["window_end_mono"] = _clock["t0_mono"] + DURATION
    _clock["next_index"] = 0
    _clock["started_records"] = 0
    _clock["flows_spawned"] = 0
    _clock["dropped_after_window"] = 0
    _clock["scheduler_started"] = False
    _clock["records_file"] = open(RESULTS_DIR / "flows.jsonl", "w", encoding="utf-8")
    (RESULTS_DIR / "schedule.json").write_text(
        json.dumps(_schedule_metadata(now_wall), indent=2), encoding="utf-8"
    )


def _schedule_metadata(now_wall: float) -> dict[str, Any]:
    return {
        "run_id": RUN_ID,
        "manifest": str(MANIFEST_PATH),
        "mode": MODE,
        "base_url": BASE_URL,
        "service_id": SERVICE_ID,
        "rate_flows_per_second": RATE,
        "duration_seconds": DURATION,
        "start_delay_seconds": START_DELAY,
        "total_flows": TOTAL_FLOWS,
        "manifest_total_flows": MANIFEST_FLOWS,
        "index_offset": INDEX_OFFSET,
        "payers": PAYER_COUNT,
        "payments_per_payer": PAYMENTS_PER_PAYER,
        "meter_start": METER_START,
        "users_requested": USERS_REQUESTED,
        "read_timeout_seconds": READ_TIMEOUT_S,
        "connect_timeout_seconds": CONNECT_TIMEOUT_S,
        "locust_test_start_epoch": now_wall,
        "measurement_start_epoch": _clock["t0_wall"],
        "planned_last_slot_epoch": _clock["t0_wall"] + (TOTAL_FLOWS - 1) / RATE,
        "measurement_end_epoch": _clock["t0_wall"] + DURATION,
        "flows_scheduled": TOTAL_FLOWS,
        "flows_claimed": _clock["next_index"],
        "flows_spawned": _clock["flows_spawned"],
        "flows_recorded": _clock["started_records"],
        "dropped_after_window": _clock["dropped_after_window"],
        "max_concurrent_users_configured": USERS_REQUESTED,
    }


@events.test_stop.add_listener
def _on_test_stop(*_args, **_kwargs) -> None:
    handle = _clock["records_file"]
    if handle is not None:
        handle.flush()
    try:
        (RESULTS_DIR / "schedule.json").write_text(
            json.dumps(_schedule_metadata(_clock["t0_wall"] - START_DELAY), indent=2),
            encoding="utf-8",
        )
    except OSError:
        pass


@events.quitting.add_listener
def _on_quitting(*_args, **_kwargs) -> None:
    handle = _clock["records_file"]
    if handle is not None:
        handle.flush()
        handle.close()
        _clock["records_file"] = None


if MODE == "open-loop":

    class PayerFlowUser(User):
        host = BASE_URL
        wait_time = constant(3600)

        @task
        def coordinate(self) -> None:
            if _clock["t0_mono"] is None:
                return
            if _clock["scheduler_started"]:
                gevent.sleep(3600)
                return
            _clock["scheduler_started"] = True

            delay = _clock["t0_mono"] - time.monotonic()
            if delay > 0:
                gevent.sleep(delay)

            session = requests.Session()
            adapter = HTTPAdapter(pool_connections=1, pool_maxsize=POOL_MAXSIZE)
            session.mount("http://", adapter)
            session.mount("https://", adapter)
            flows = []
            try:
                for local_index in range(TOTAL_FLOWS):
                    scheduled_mono = _clock["t0_mono"] + local_index / RATE
                    wait = scheduled_mono - time.monotonic()
                    if wait > 0:
                        gevent.sleep(wait)
                    if time.monotonic() >= _clock["window_end_mono"]:
                        _clock["dropped_after_window"] += 1
                        continue
                    _clock["flows_spawned"] += 1
                    flows.append(
                        gevent.spawn(
                            _execute_flow,
                            local_index,
                            session=session,
                            environment=self.environment,
                            locust_client=None,
                        )
                    )
                gevent.joinall(flows)
            finally:
                session.close()
            gevent.sleep(3600)

else:

    class PayerFlowUser(HttpUser):
        host = BASE_URL
        wait_time = constant(0)

        @task
        def payment_flow(self) -> None:
            if _clock["t0_mono"] is None:
                return
            index = _claim_index()
            if index is None:
                gevent.sleep(0.25)
                return
            scheduled_mono = _clock["t0_mono"] + index / RATE
            delay = scheduled_mono - time.monotonic()
            if delay > 0:
                gevent.sleep(delay)
            if time.monotonic() >= _clock["window_end_mono"]:
                _clock["dropped_after_window"] += 1
                return
            if _clock["records_file"] is None:
                return
            _clock["flows_spawned"] += 1
            _execute_flow(
                index,
                session=None,
                environment=self.environment,
                locust_client=self.client,
            )
