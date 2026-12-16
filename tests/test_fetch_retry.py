"""fetch() retries transient failures (law.moj.gov.tw answers HTTP 500 at times)."""

import os
import sys
import email.message
import urllib.error

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import fetch_laws  # noqa: E402
from fetch_laws import Blocked, fetch  # noqa: E402

URL = "https://law.moj.gov.tw/api/ch/order/json"


class FakeResp:
    def __init__(self, body: bytes):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self.body


def make_urlopen(outcomes):
    """Each outcome is an int status (raise HTTPError) or bytes (success)."""
    calls = []

    def urlopen(req, **kwargs):
        calls.append(req)
        outcome = outcomes[min(len(calls) - 1, len(outcomes) - 1)]
        if isinstance(outcome, int):
            raise urllib.error.HTTPError(URL, outcome, "err", email.message.Message(), None)
        return FakeResp(outcome)

    return urlopen, calls


def test_retries_500_then_succeeds(monkeypatch):
    sleeps = []
    urlopen, calls = make_urlopen([500, 500, b"PK\x03\x04zip"])
    monkeypatch.setattr(fetch_laws.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(fetch_laws.time, "sleep", sleeps.append)

    assert fetch(URL) == b"PK\x03\x04zip"
    assert len(calls) == 3
    assert sleeps == [3, 6]


def test_gives_up_after_attempts(monkeypatch):
    urlopen, calls = make_urlopen([500])
    monkeypatch.setattr(fetch_laws.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(fetch_laws.time, "sleep", lambda s: None)

    with pytest.raises(urllib.error.HTTPError):
        fetch(URL)
    assert len(calls) == fetch_laws.FETCH_ATTEMPTS


def test_404_is_not_retried(monkeypatch):
    urlopen, calls = make_urlopen([404])
    monkeypatch.setattr(fetch_laws.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(fetch_laws.time, "sleep", lambda s: pytest.fail("不該重試 404"))

    with pytest.raises(urllib.error.HTTPError):
        fetch(URL)
    assert len(calls) == 1


def test_bot_check_is_not_retried(monkeypatch):
    urlopen, calls = make_urlopen([b"<html>Just a moment...</html>"])
    monkeypatch.setattr(fetch_laws.urllib.request, "urlopen", urlopen)

    with pytest.raises(Blocked):
        fetch(URL)
    assert len(calls) == 1
