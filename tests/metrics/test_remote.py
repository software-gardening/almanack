"""
Testing metrics/remote functionality
"""

import pytest
import requests

from almanack.metrics import remote
from almanack.metrics.remote import request_with_backoff


def test_request_with_backoff_resolves_doi() -> None:
    """
    Tests request_with_backoff resolves a real DOI endpoint.
    """

    doi_url = "https://doi.org/10.5281/zenodo.14888111"
    response = request_with_backoff(
        "HEAD",
        doi_url,
        headers={"accept": "application/json"},
        timeout=30,
        allow_redirects=True,
        max_retries=5,
        base_backoff=1,
        backoff_multiplier=2,
    )

    if response is None or response.status_code != 200:
        pytest.skip("DOI endpoint unavailable for live resolution check")

    assert response.status_code == 200


class _FakeResponse:
    """Minimal stand-in for requests.Response."""

    def __init__(self, status_code: int, headers=None, payload=None) -> None:
        self.status_code = status_code
        self.headers = headers or {}
        self._payload = payload if payload is not None else {}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}", response=self)

    def json(self) -> dict:
        return self._payload


def test_request_with_backoff_honors_retry_after(monkeypatch) -> None:
    """
    A 429 with Retry-After waits at least that long (capped), then succeeds.
    """

    responses = iter([_FakeResponse(429, {"Retry-After": "7"}), _FakeResponse(200)])
    sleeps: list = []
    monkeypatch.setattr(requests, "request", lambda **_: next(responses))
    monkeypatch.setattr(remote.time, "sleep", sleeps.append)

    response = request_with_backoff("GET", "https://example.com", base_backoff=1)

    assert response is not None
    assert response.status_code == 200
    assert sleeps == [7]


def test_request_with_backoff_caps_retry_after(monkeypatch) -> None:
    """
    An absurd Retry-After value cannot stall a run.
    """

    responses = iter([_FakeResponse(429, {"Retry-After": "99999"}), _FakeResponse(200)])
    sleeps: list = []
    monkeypatch.setattr(requests, "request", lambda **_: next(responses))
    monkeypatch.setattr(remote.time, "sleep", sleeps.append)

    request_with_backoff("GET", "https://example.com")

    assert sleeps == [remote.MAX_RETRY_AFTER_SECONDS]


def test_get_api_data_records_transient_failure(monkeypatch) -> None:
    """
    Persistent 429s return {} and are recorded as unavailable data,
    unlike a definitive 404 which is not.
    """

    monkeypatch.setattr(remote.time, "sleep", lambda _: None)
    remote.REMOTE_DATA_FAILURES.clear()

    monkeypatch.setattr(requests, "request", lambda **_: _FakeResponse(429))
    assert remote.get_api_data(api_endpoint="https://example.com/a") == {}
    assert remote.REMOTE_DATA_FAILURES == ["https://example.com/a"]

    remote.REMOTE_DATA_FAILURES.clear()
    monkeypatch.setattr(requests, "request", lambda **_: _FakeResponse(404))
    assert remote.get_api_data(api_endpoint="https://example.com/b") == {}
    assert remote.REMOTE_DATA_FAILURES == []


def test_request_with_backoff_sends_almanack_user_agent(monkeypatch) -> None:
    """
    Requests identify as almanack (not python-requests) and keep caller headers.
    """

    seen: list = []

    def _fake_request(**kwargs):
        seen.append(kwargs["headers"])
        return _FakeResponse(200)

    monkeypatch.setattr(requests, "request", _fake_request)

    request_with_backoff("GET", "https://example.com", headers={"accept": "text/html"})

    assert seen[0]["User-Agent"].startswith("almanack/")
    assert seen[0]["accept"] == "text/html"
