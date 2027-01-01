"""How the connection to a Gaming Status Server behaves when things go wrong.
Both agents share gsa_server.py."""

import json
from unittest.mock import MagicMock

import gsa_server
import pytest

WELCOME = {"type": "welcome", "server": {"version": "1.0.1"}, "device": {"label": "PC"}}
UNREADABLE = {"type": "message", "topic": "x", "encoding": "base64", "payload": 5}


class Closed(gsa_server.ConnectionClosed):
    def __init__(self, code):
        self.rcvd = MagicMock(code=code)


class Socket:
    """A connection that answers with the given messages, in order."""

    def __init__(self, *messages):
        self.messages = list(messages)
        self.closed = False

    def send(self, _data):
        assert not self.closed

    def recv(self, timeout=None):
        message = self.messages.pop(0) if self.messages else Closed(1006)
        if isinstance(message, Exception):
            raise message
        return message if isinstance(message, str) else json.dumps(message)

    def close(self):
        self.closed = True


@pytest.fixture
def run(monkeypatch):
    """Runs a client against one outcome per connection attempt until they run
    out, without waiting. Returns the client; .waits has its delays."""
    monkeypatch.setattr(gsa_server, "WEBSOCKETS_ERROR", "")

    def run(*outcomes, home=""):
        outcomes = list(outcomes)
        client = gsa_server.ServerClient("https://gaming.example.com", "token", home=home,
                                         log=lambda text: client.logged.append(text))
        client.logged, client.waits, client.tried = [], [], []
        client.on_connect, client.on_disconnect = MagicMock(), MagicMock()

        def connect(url, **_kwargs):
            client.tried.append(url)
            outcome = outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        def wait(seconds):
            client.waits.append(seconds)
            if not outcomes:
                client._stop.set()

        monkeypatch.setattr(gsa_server, "connect", connect)
        monkeypatch.setattr(client._stop, "wait", wait)
        client._run()
        return client

    return run


def test_a_proxy_it_cant_use_is_tried_again(run):
    error = ImportError("python-socks is required to use a SOCKS proxy")
    client = run(error, error, error)
    assert client.waits == [1, 2, 4]
    assert "python-socks is required" in client.status
    assert not client.stopped


def test_an_odd_error_at_home_still_tries_the_public_address(run):
    client = run(ImportError("no proxy"), Socket(WELCOME, Closed(1001)),
                 home="http://192.168.1.5:8080")
    assert len(client.tried) == 2
    client.on_connect.assert_called_once()


def test_a_reply_it_cant_read_is_tried_again(run):
    client = run(Socket("[" * 200_000), Socket(WELCOME, Closed(1001)))
    client.on_connect.assert_called_once()


@pytest.mark.parametrize("messages", [
    ({**WELCOME, "server": "1.0.1"},),
    (WELCOME, UNREADABLE),
    (WELCOME, "[" * 200_000),
], ids=["server", "payload", "nesting"])
def test_a_badly_formed_message_reconnects(run, messages):
    bad = Socket(*messages)
    client = run(bad, Socket(WELCOME, Closed(1001)))
    assert bad.closed
    assert client.on_disconnect.call_count == 2
    client.on_connect.assert_called()
    assert client.waits == [1, 1]
    assert "after an error" in " ".join(client.logged)


def test_an_error_after_every_connect_slows_down(run):
    client = run(*(Socket(WELCOME, UNREADABLE) for _ in range(9)))
    assert client.waits == [1, 2, 4, 8, 16, 32, 60, 60, 60]
    assert len(client.logged) == 2 * 9  # connected, then dropped
    assert not client.is_connected()


def test_what_was_waiting_for_an_answer_is_finished(run, monkeypatch):
    info = gsa_server.MessageInfo(7)
    bad = Socket(WELCOME, UNREADABLE)
    monkeypatch.setattr(gsa_server.ServerClient, "_connected",
                        lambda self, ws, *_: (setattr(self, "_ws", ws),
                                              self._pending.update({7: info})))
    client = run(bad)
    assert client._pending == {}
    assert info._event.is_set() and not info.is_published()


# --- Unchanged ---
def test_a_refused_device_stops(run):
    client = run(Socket({"type": "error", "code": "unauthorized", "message": "Pair again."}))
    assert (client.status, client.stopped, client.waits) == ("Pair again.", True, [])


def test_waiting_for_approval(run):
    pending = {"type": "error", "code": "pending_approval", "message": "Waiting for approval."}
    client = run(Socket(pending), Socket(pending))
    assert client.waits == [gsa_server.APPROVAL_RETRY] * 2
    assert not client.stopped


def test_a_revoked_device_stops(run):
    code = next(iter(gsa_server._STOP_CODES))
    client = run(Socket(WELCOME, Closed(code)))
    assert (client.status, client.stopped) == (gsa_server._STOP_CODES[code], True)


def test_a_lost_connection_is_tried_again_at_once(run):
    client = run(*(Socket(WELCOME, Closed(1006)) for _ in range(3)))
    assert client.waits == [1, 1, 1]


def test_an_unreachable_server_is_tried_less_often(run):
    client = run(*[OSError("no route")] * 3)
    assert client.waits == [1, 2, 4]
