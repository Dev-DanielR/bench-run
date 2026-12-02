"""HTTP retry / backoff helper."""

from __future__ import annotations

from bench_run.http_retry import RetryingClient, load_retry_settings, request_with_retry


class _FakeResp:
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code


class _FlakyClient:
    def __init__(self, sequence: list[object]) -> None:
        self.sequence = list(sequence)
        self.calls = 0

    def request(self, method: str, url: str, **kwargs):
        self.calls += 1
        item = self.sequence.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def test_load_retry_settings_env(monkeypatch):
    monkeypatch.setenv("BENCH_RUN_HTTP_RETRIES", "5")
    monkeypatch.setenv("BENCH_RUN_HTTP_BACKOFF", "0.01")
    assert load_retry_settings() == (5, 0.01)


def test_retries_on_503(monkeypatch):
    monkeypatch.setenv("BENCH_RUN_HTTP_BACKOFF", "0")
    client = _FlakyClient([_FakeResp(503), _FakeResp(503), _FakeResp(200)])
    r = request_with_retry(client, "GET", "/x", retries=3, backoff_s=0)
    assert r.status_code == 200
    assert client.calls == 3


def test_retries_on_connect_error(monkeypatch):
    monkeypatch.setenv("BENCH_RUN_HTTP_BACKOFF", "0")

    class ConnectError(Exception):
        pass

    client = _FlakyClient([ConnectError("boom"), _FakeResp(200)])
    r = request_with_retry(client, "GET", "/x", retries=2, backoff_s=0)
    assert r.status_code == 200
    assert client.calls == 2


def test_retrying_client_get():
    raw = _FlakyClient([_FakeResp(200)])
    wrapped = RetryingClient(raw, retries=1, backoff_s=0)
    assert wrapped.get("/health").status_code == 200


def test_connect_error_exhausted_raises(monkeypatch):
    """Unit network-drop: retries exhausted → raise (no silent success)."""
    monkeypatch.setenv("BENCH_RUN_HTTP_BACKOFF", "0")

    class ConnectError(Exception):
        pass

    client = _FlakyClient(
        [ConnectError("down"), ConnectError("down"), ConnectError("down")]
    )
    try:
        request_with_retry(client, "GET", "/x", retries=2, backoff_s=0)
        raised = False
    except ConnectError:
        raised = True
    assert raised
    assert client.calls == 3
