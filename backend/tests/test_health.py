from unittest import mock

import pytest


def test_live(client):
    assert client.get("/health/live").json() == {"status": "ok"}


@pytest.mark.django_db
def test_ready_all_green(client):
    resp = client.get("/health/ready")
    assert resp.status_code == 200, resp.json()
    assert resp.json()["checks"] == {"database": "ok", "cache": "ok", "broker": "ok"}


@pytest.mark.django_db
def test_ready_reports_failure(client):
    with mock.patch("core.api.health._cache", side_effect=ConnectionError):
        resp = client.get("/health/ready")
    assert resp.status_code == 503
    assert resp.json()["checks"]["cache"] == "error: ConnectionError"
