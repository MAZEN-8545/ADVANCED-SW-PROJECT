"""Nightly settlement download/reconciliation job tests."""

import json
from datetime import date
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import func, select

from app.reconciliation import ReconciliationService
from app.reconciliation.models import ReconciliationReport, SettlementFile
from scripts import reconcile_settlements as script
from scripts.reconcile_settlements import (
    download_settlement,
    reconcile_settlements,
    settlement_url,
)

HEADER = "biller_reference,paylink_reference,amount,status,paid_at"
DAY = date(2026, 12, 18)


def test_settlement_url_normalizes_trailing_slash():
    assert settlement_url("http://electroco:9001/") == "http://electroco:9001/settlements/latest"


def test_download_settlement_fetches_latest_csv():
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, text=f"{HEADER}\n")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with client:
        text = download_settlement(
            client,
            code="ELECTROCO",
            config={"base_url": "http://electroco:9001/", "timeout_s": 5},
        )

    assert text == f"{HEADER}\n"
    assert [str(request.url) for request in requests] == [
        "http://electroco:9001/settlements/latest"
    ]


def test_download_settlement_requires_base_url():
    client = httpx.Client(transport=httpx.MockTransport(lambda _request: None))
    with client, pytest.raises(ValueError, match="base_url"):
        download_settlement(client, code="ELECTROCO", config={})


def test_reconcile_settlements_downloads_all_billers_and_commits_reports(sessions):
    service = ReconciliationService(known_billers=frozenset({"ELECTROCO", "AQUACO"}))
    calls = []

    def fetch(code, config):
        calls.append((code, dict(config)))
        return f"{HEADER}\n"

    billers = {
        "electroco": {"base_url": "http://electroco:9001"},
        "AQUACO": {"base_url": "http://aquaco:9002"},
    }

    results = reconcile_settlements(
        sessions,
        service,
        billers,
        settlement_date=DAY,
        fetch=fetch,
    )

    assert calls == [
        ("ELECTROCO", {"base_url": "http://electroco:9001"}),
        ("AQUACO", {"base_url": "http://aquaco:9002"}),
    ]
    assert [(result.biller_code, result.ok, result.differences) for result in results] == [
        ("ELECTROCO", True, 0),
        ("AQUACO", True, 0),
    ]
    assert all(result.report_id is not None for result in results)

    with sessions() as session:
        reports = session.scalars(select(ReconciliationReport)).all()
        assert {report.biller_code for report in reports} == {"ELECTROCO", "AQUACO"}
        files = session.scalars(select(SettlementFile)).all()
        assert {file.file_name for file in files} == {
            "electroco-2026-12-18.csv",
            "aquaco-2026-12-18.csv",
        }


def test_reconcile_settlements_isolates_biller_failures(sessions):
    service = ReconciliationService(known_billers=frozenset({"ELECTROCO", "AQUACO"}))

    def fetch(code, _config):
        if code == "ELECTROCO":
            raise httpx.ConnectError("electroco down")
        return f"{HEADER}\n"

    results = reconcile_settlements(
        sessions,
        service,
        {
            "ELECTROCO": {"base_url": "http://electroco:9001"},
            "AQUACO": {"base_url": "http://aquaco:9002"},
        },
        settlement_date=DAY,
        fetch=fetch,
    )

    assert [(result.biller_code, result.ok) for result in results] == [
        ("ELECTROCO", False),
        ("AQUACO", True),
    ]
    assert results[0].error is not None and "electroco down" in results[0].error
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(ReconciliationReport)) == 1


def test_reconcile_settlements_rejects_unknown_biller_without_fetching(sessions):
    service = ReconciliationService(known_billers=frozenset({"ELECTROCO"}))
    fetched = []

    results = reconcile_settlements(
        sessions,
        service,
        {"ELECTROCO": {"base_url": "http://electroco:9001"}},
        settlement_date=DAY,
        fetch=lambda code, _config: fetched.append(code) or f"{HEADER}\n",
        codes=["UNKNOWN"],
    )

    assert fetched == []
    assert len(results) == 1
    assert results[0].ok is False
    assert results[0].error == "unknown or unconfigured biller"


def test_reconcile_settlements_invalid_csv_creates_no_report(sessions):
    service = ReconciliationService(known_billers=frozenset({"ELECTROCO"}))

    results = reconcile_settlements(
        sessions,
        service,
        {"ELECTROCO": {"base_url": "http://electroco:9001"}},
        settlement_date=DAY,
        fetch=lambda _code, _config: "wrong,header\n",
    )

    assert results[0].ok is False
    assert results[0].error is not None
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(ReconciliationReport)) == 0
        assert session.scalar(select(func.count()).select_from(SettlementFile)) == 0


def test_main_runs_configured_billers_and_prints_json(monkeypatch, sessions, capsys):
    import app.main as app_main
    import app.shared.db as shared_db

    service = ReconciliationService(known_billers=frozenset({"ELECTROCO", "AQUACO"}))
    fake_app = SimpleNamespace(state=SimpleNamespace(reconciliation_service=service))
    original_client = httpx.Client
    transport = httpx.MockTransport(lambda _request: httpx.Response(200, text=f"{HEADER}\n"))
    monkeypatch.setattr(
        script,
        "load_config",
        lambda: {
            "billers": {
                "ELECTROCO": {"base_url": "http://electroco:9001"},
                "AQUACO": {"base_url": "http://aquaco:9002"},
            }
        },
    )
    monkeypatch.setattr(app_main, "create_default_app", lambda: fake_app)
    monkeypatch.setattr(shared_db, "SessionLocal", sessions)
    monkeypatch.setattr(httpx, "Client", lambda: original_client(transport=transport))

    assert script.main(["--date", "2026-12-18"]) == 0

    payload = json.loads(capsys.readouterr().out)
    assert [(item["biller_code"], item["ok"]) for item in payload] == [
        ("ELECTROCO", True),
        ("AQUACO", True),
    ]
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(ReconciliationReport)) == 2


def test_main_requires_configured_auth_secret(monkeypatch, capsys):
    import app.main as app_main

    monkeypatch.setattr(
        script,
        "load_config",
        lambda: {"billers": {"ELECTROCO": {"base_url": "http://electroco:9001"}}},
    )
    monkeypatch.setattr(
        app_main,
        "create_default_app",
        lambda: SimpleNamespace(state=SimpleNamespace(reconciliation_service=None)),
    )

    assert script.main(["--date", "2026-12-18"]) == 2
    assert "AUTH_TOKEN_SECRET" in capsys.readouterr().err


def test_main_rejects_config_without_billers_mapping(monkeypatch, capsys):
    monkeypatch.setattr(script, "load_config", lambda: {"billers": []})

    assert script.main(["--date", "2026-12-18"]) == 2
    assert "no 'billers' mapping" in capsys.readouterr().err
