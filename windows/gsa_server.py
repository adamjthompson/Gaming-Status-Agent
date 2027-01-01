"""Gaming Status Server support: pairing, and a client that stands in for paho.

The agent talks to Home Assistant through a paho MQTT client. ServerClient
offers the methods the agent calls on that client (publish, subscribe,
message_callback_add, will_set, loop_start, disconnect, ...), but carries them
over a WebSocket to a Gaming Status Server, which relays them to the broker.
The rest of the agent doesn't need to know which one it has.

The protocol is described in PROTOCOL.md at
https://github.com/adamjthompson/Gaming-Status-Server. Nothing here is
Windows-only: linux/gsa_server.py is an identical copy for the Linux agent and
the Steam Deck plugin. Change both together (the release checks they match).
"""

import base64
import json
import os
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

# The Windows exe always includes websockets. On Linux it's installed
# separately, so the agent must still start without it: only the server
# connection needs it, and it says what to install (see WEBSOCKETS_ERROR).
WEBSOCKETS_MIN = (14, 0)  # keep-alive pings in the sync client, InvalidStatus
try:
    import websockets
    from websockets.exceptions import ConnectionClosed, InvalidStatus
    from websockets.sync.client import connect
    _found = tuple(int(part) for part in websockets.__version__.split(".")[:2] if part.isdigit())
    WEBSOCKETS_ERROR = "" if _found >= WEBSOCKETS_MIN else (
        f"websockets {websockets.__version__} is too old; version 14 or later is needed.")
except ImportError as e:
    connect = None
    WEBSOCKETS_ERROR = f"the websockets package isn't installed ({e})."

    class ConnectionClosed(Exception):
        pass

    class InvalidStatus(Exception):
        pass

PROTOCOL_VERSION = 1

# paho's return codes, so the agent's existing checks work unchanged.
MQTT_ERR_SUCCESS = 0
MQTT_ERR_NO_CONN = 4
MQTT_ERR_CONN_LOST = 7

# Ubisoft achievement icons are sent in bursts of hundreds or thousands. The
# Server relays a device's messages in order and slows a device down once it
# sends faster than its limits, so a game starting mid-burst would wait behind
# the icons still in line. Icons are therefore sent only while nothing else is
# waiting to go, and paced a little under the Server's limits (from its
# welcome; these are the Server's defaults, for one that doesn't say), so the
# Server never has to slow this device down.
BULK_TOPIC_MARKER = "/ubisoft/icon/"
DEFAULT_LIMITS = {"messages_per_second": 20, "message_burst": 500,
                  "bytes_per_second": 512 * 1024, "byte_burst": 16 * 1024 * 1024}
PACE_SHARE = 0.9    # of the Server's rates
BURST_SHARE = 0.8   # of its burst allowances

# The address at home is tried first and given little time, so being away
# from home costs a few seconds, not a long wait, before the public address.
HOME_TIMEOUT = 3
PUBLIC_TIMEOUT = 10
# While on the public address, how often to check whether the address at
# home answers again, and how many answers in a row it takes to move back.
HOME_CHECK_INTERVAL = 180
HOME_CHECKS_NEEDED = 2
APPROVAL_RETRY = 60
MAX_MESSAGE = 1024 * 1024

# Close codes after which reconnecting can't help (see PROTOCOL.md).
_STOP_CODES = {
    4001: "This device isn't paired with the server any more. Pair it again with a new invite.",
    4004: "Another copy of Gaming Status Agent connected with this device's pairing, so this one stopped.",
    4005: "This device was revoked on the server. Pair it again with a new invite.",
    4006: "The server didn't accept this version of Gaming Status Agent. Update Gaming Status Agent or the server.",
}
_STOP_ERRORS = {"unauthorized", "unsupported_protocol", "forbidden", "bad_request"}


class PairingError(Exception):
    """Why pairing failed, in words to show the user."""


# Where Linux distributions keep the trusted certificates. Python normally
# finds them itself, but one built elsewhere and shipped with an app (Decky
# Loader's, on a Steam Deck) can look in a folder that doesn't exist there.
_CA_BUNDLES = (
    "/etc/ssl/certs/ca-certificates.crt",   # Debian, Ubuntu, Arch, SteamOS
    "/etc/pki/tls/certs/ca-bundle.crt",     # Fedora, RHEL
    "/etc/ssl/ca-bundle.pem",               # openSUSE
    "/etc/ssl/cert.pem",                    # Alpine, macOS
)
_SSL_CONTEXT = []


def ssl_context():
    """A TLS context that verifies servers against the system's certificates."""
    if not _SSL_CONTEXT:
        context = ssl.create_default_context()
        # Python 3.13 and later also refuse certificates that leave out optional
        # details, as a homemade certificate authority's often do. Everything
        # else about them is still checked.
        context.verify_flags &= ~ssl.VERIFY_X509_STRICT
        if not context.cert_store_stats().get("x509_ca"):
            for bundle in _CA_BUNDLES:
                if os.path.isfile(bundle):
                    try:
                        context.load_verify_locations(cafile=bundle)
                        break
                    except (OSError, ssl.SSLError):
                        continue
        _SSL_CONTEXT.append(context)
    return _SSL_CONTEXT[0]


# --- addresses and pairing --------------------------------------------------

def normalize_server_url(text, default_scheme="https"):
    """A server address as scheme://host[:port][/path] without a trailing
    slash. Raises PairingError if it isn't one. An empty address returns ""."""
    text = (text or "").strip()
    if not text:
        return ""
    if "://" not in text:
        text = f"{default_scheme}://{text}"
    parts = urllib.parse.urlsplit(text)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.query or parts.fragment:
        raise PairingError(f"{text!r} isn't a server address. It should look like "
                           "https://gaming.example.com.")
    return f"{parts.scheme}://{parts.netloc}{parts.path}".rstrip("/")


def parse_invite(link_or_server, code=""):
    """(server address, code) from an invite link, or from a server address
    and a separately typed code."""
    text = (link_or_server or "").strip()
    code = (code or "").strip()
    if "/pair/" in text:
        text, link_code = text.rsplit("/pair/", 1)
        code = code or link_code
    if not text:
        raise PairingError("Paste the invite link you were sent.")
    server = normalize_server_url(text)
    if not code:
        raise PairingError("Paste the whole invite link, or enter the code that came with it.")
    return server, code


def _error_body(error):
    """The message a server sent with an HTTP error, if any."""
    try:
        body = json.loads(error.read(65536))
        return str(body.get("message") or "")
    except Exception:
        return ""


def pair(server, code, device_name, profile, agent, version, timeout=15):
    """Exchange an invite code for this device's token.

    Returns {"server", "token", "label", "profile", "approved"}. Raises
    PairingError with a message for the user.
    """
    request = urllib.request.Request(
        server + "/api/v1/pair",
        data=json.dumps({"code": code, "device": {
            "name": device_name, "profile": profile, "agent": agent, "version": version,
        }}).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "User-Agent": f"Gaming-Status-Agent/{version}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=ssl_context()) as response:
            reply = json.loads(response.read(65536))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise PairingError(f"{server} doesn't look like a Gaming Status Server. "
                               "Check the invite link.") from None
        raise PairingError(_error_body(e) or f"The server answered with an error (HTTP {e.code}).") from None
    except (urllib.error.URLError, OSError) as e:
        reason = getattr(e, "reason", e)
        raise PairingError(f"Couldn't reach {server}: {reason}") from None
    except ValueError:
        raise PairingError(f"{server} doesn't look like a Gaming Status Server.") from None

    device = reply.get("device") if isinstance(reply, dict) else None
    token = reply.get("token") if isinstance(reply, dict) else None
    if not isinstance(token, str) or not token or not isinstance(device, dict):
        raise PairingError(f"{server} sent an answer Gaming Status Agent doesn't understand.")
    return {
        "server": server,
        "token": token,
        "label": str(device.get("label") or device_name),
        "profile": str(device.get("profile") or profile),
        "approved": bool(device.get("approved", True)),
    }


def _ws_url(server):
    if server.startswith("https://"):
        return "wss://" + server[len("https://"):] + "/api/v1/agent"
    return "ws://" + server[len("http://"):] + "/api/v1/agent"


def _describe(error):
    if isinstance(error, InvalidStatus):
        return f"HTTP {error.response.status_code}"
    if isinstance(error, TimeoutError):
        return "no answer"
    return str(error) or type(error).__name__


# --- the paho stand-in -------------------------------------------------------

class MessageInfo:
    """What publish() returns, like paho's MQTTMessageInfo."""

    def __init__(self, mid, rc=MQTT_ERR_SUCCESS):
        self.mid = mid
        self.rc = rc
        self._event = threading.Event()
        self._published = False
        if rc != MQTT_ERR_SUCCESS:
            self._event.set()

    def _finish(self, published):
        self._published = published
        self._event.set()

    def wait_for_publish(self, timeout=None):
        self._event.wait(timeout)

    def is_published(self):
        return self._published


class Message:
    """A message from the server, shaped like paho's MQTTMessage."""

    def __init__(self, topic, payload, retain):
        self.topic = topic
        self.payload = payload
        self.retain = retain
        self.qos = 1


class _Stop(Exception):
    """Reconnecting can't help; the message says why."""


class _RetryLater(Exception):
    def __init__(self, message, wait=None):
        super().__init__(message)
        self.wait = wait


class _Pacer:
    """The Server's per-device limits, mirrored: token buckets for messages
    and bytes. Every message takes from them; only icons wait for them."""

    def __init__(self, now):
        self._last = now
        self.set_limits(DEFAULT_LIMITS)
        self._tokens = list(self._bursts)

    def set_limits(self, limits):
        def number(key):
            try:
                value = float(limits.get(key))
            except (AttributeError, TypeError, ValueError):
                value = 0.0
            return value if value > 0 else float(DEFAULT_LIMITS[key])
        self._rates = (number("messages_per_second") * PACE_SHARE,
                       number("bytes_per_second") * PACE_SHARE)
        self._bursts = (number("message_burst") * BURST_SHARE,
                        number("byte_burst") * BURST_SHARE)
        if hasattr(self, "_tokens"):
            self._tokens = [min(t, b) for t, b in zip(self._tokens, self._bursts)]

    def _refill(self, now):
        elapsed = max(0.0, now - self._last)
        self._last = now
        self._tokens = [min(b, t + elapsed * r)
                        for t, b, r in zip(self._tokens, self._bursts, self._rates)]

    def wait_for(self, size, now):
        """Seconds until a message of size bytes fits (0 if it does now)."""
        self._refill(now)
        wait = 0.0
        for tokens, cost, rate in zip(self._tokens, (1, size), self._rates):
            if tokens < cost:
                wait = max(wait, (cost - tokens) / rate)
        return wait

    def take(self, size, now):
        self._refill(now)
        self._tokens = [t - cost for t, cost in zip(self._tokens, (1, size))]


def _payload_frame(payload):
    if payload is None:
        data = b""
    elif isinstance(payload, (bytes, bytearray)):
        data = bytes(payload)
    else:
        data = str(payload).encode("utf-8")
    try:
        return {"payload": data.decode("utf-8"), "encoding": "utf-8"}
    except UnicodeDecodeError:
        return {"payload": base64.b64encode(data).decode("ascii"), "encoding": "base64"}


def _frame_payload(msg):
    payload = msg.get("payload", "")
    if msg.get("encoding") == "base64":
        return base64.b64decode(payload)
    return str(payload).encode("utf-8")


class ServerClient:
    """Connects to a Gaming Status Server in a background thread, retrying
    until disconnect() is called, and calls on_connect after every welcome,
    as paho does after every connect, so the agent re-sends its state.

    With a home address, that address is tried first and the public one
    after it. While on the public address, the home address is checked every
    few minutes, and the connection moves back once it answers. The server
    replaces the old connection without publishing Offline.
    """

    def __init__(self, server, token, home="", agent="", version="", log=None, on_status=None):
        self.on_connect = None
        self.on_disconnect = None
        self.on_publish = None
        self.on_message = None
        self._server = server
        self._home = home
        self._token = token
        self._agent = agent
        self._version = version
        self._log = log or (lambda message: None)
        self._on_status = on_status
        self._will = None
        self._callbacks = {}
        self._lock = threading.Lock()
        self._send_lock = threading.Lock()
        # Icons wait while any other message is waiting to go (see
        # BULK_TOPIC_MARKER); _urgent counts those.
        self._turns = threading.Condition()
        self._urgent = 0
        self._pacer = _Pacer(time.monotonic())
        self._ws = None
        self._pending = {}
        self._next_id = 1
        self._stop = threading.Event()
        self._bye = False
        self._thread = None
        self._min_delay = 1
        self._max_delay = 60
        self.status = "Connecting"
        self.stopped = False
        self.address = ""          # "home" or "public" while connected
        self.server_version = ""
        self.device_label = ""

    # paho's setup calls -------------------------------------------------------

    def will_set(self, topic, payload=None, qos=0, retain=False):
        self._will = {"topic": topic, "retain": bool(retain), "qos": 1 if qos else 0,
                      **_payload_frame(payload)}

    def message_callback_add(self, topic, callback):
        self._callbacks[topic] = callback

    def reconnect_delay_set(self, min_delay=1, max_delay=60):
        self._min_delay, self._max_delay = min_delay, max_delay

    def connect_async(self, *args, **kwargs):
        """The addresses were given when this client was made."""

    def loop_start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, daemon=True, name="GamingStatusServer")
            self._thread.start()

    def loop_stop(self):
        """Nothing to do: disconnect() says goodbye and ends the thread."""

    def loop_write(self):
        """Nothing to do: every send is immediate."""

    def is_connected(self):
        return self._ws is not None

    def disconnect(self):
        """Say goodbye, so the server doesn't publish the will, and stop."""
        self._bye = True
        self._stop.set()
        with self._turns:
            self._turns.notify_all()
        ws = self._ws
        if ws is not None:
            try:
                with self._send_lock:
                    ws.send(json.dumps({"type": "bye"}))
            except Exception:
                pass
            try:
                ws.close()
            except Exception:
                pass
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=5)
        return MQTT_ERR_SUCCESS

    # paho's publish and subscribe ---------------------------------------------

    def publish(self, topic, payload=None, qos=0, retain=False):
        body = _payload_frame(payload)
        size = len(body["payload"]) + len(str(topic)) + 100
        bulk = BULK_TOPIC_MARKER in str(topic)
        stopping = False
        holds_turn = False      # True while this message holds icons back
        if self._ws is not None:
            stopping = not self._wait_turn(size, bulk)
            holds_turn = not bulk
        try:
            with self._lock:
                mid = self._next_id
                self._next_id += 1
                ws = None if stopping else self._ws
                if ws is None:
                    return MessageInfo(mid, MQTT_ERR_NO_CONN)
                info = MessageInfo(mid)
                self._pending[mid] = info
            frame = {"type": "publish", "id": mid, "topic": topic, "retain": bool(retain),
                     "qos": 1 if qos else 0, **body}
            try:
                with self._send_lock:
                    ws.send(json.dumps(frame))
            except Exception as e:
                self._log(f"Gaming Status Server: send failed: {_describe(e)}")
                with self._lock:
                    self._pending.pop(mid, None)
                info.rc = MQTT_ERR_CONN_LOST
                info._finish(False)
            return info
        finally:
            if holds_turn:
                with self._turns:
                    self._urgent -= 1
                    self._turns.notify_all()

    def _wait_turn(self, size, bulk):
        """Count a message against the Server's limits. Anything but an icon
        goes at once (and holds icons back until it's sent); an icon waits
        until nothing else is waiting and the limits allow it. False if the
        client is stopping."""
        with self._turns:
            if not bulk:
                self._urgent += 1
                self._pacer.take(size, time.monotonic())
                return True
            while not self._stop.is_set():
                wait = 0.25 if self._urgent else self._pacer.wait_for(size, time.monotonic())
                if wait <= 0:
                    self._pacer.take(size, time.monotonic())
                    return True
                self._turns.wait(min(wait, 1.0))
            return False

    def subscribe(self, topic, qos=1):
        with self._lock:
            mid = self._next_id
            self._next_id += 1
            ws = self._ws
        if ws is None:
            return MQTT_ERR_NO_CONN, mid
        try:
            with self._send_lock:
                ws.send(json.dumps({"type": "subscribe", "id": mid, "topic": topic}))
        except Exception:
            return MQTT_ERR_CONN_LOST, mid
        return MQTT_ERR_SUCCESS, mid

    # the connection ------------------------------------------------------------

    def _set_status(self, text, stopped=False):
        self.status = text
        self.stopped = stopped
        self._log(f"Gaming Status Server: {text}")
        if self._on_status:
            try:
                self._on_status(text, stopped)
            except Exception:
                pass

    def _handshake(self, server, timeout):
        """Connect and say hello. Returns (connection, welcome)."""
        if WEBSOCKETS_ERROR:
            raise _Stop(f"Can't connect to the server: {WEBSOCKETS_ERROR}")
        url = _ws_url(server)
        ws = connect(url, open_timeout=timeout, ping_interval=30, ping_timeout=30,
                     close_timeout=5, max_size=MAX_MESSAGE,
                     ssl=ssl_context() if url.startswith("wss://") else None,
                     user_agent_header=f"Gaming-Status-Agent/{self._version}")
        try:
            hello = {"type": "hello", "protocol": PROTOCOL_VERSION, "token": self._token,
                     "agent": self._agent, "version": self._version}
            if self._will:
                hello["will"] = self._will
            ws.send(json.dumps(hello))
            reply = json.loads(ws.recv(timeout=timeout))
        except Exception:
            ws.close()
            raise
        if isinstance(reply, dict) and reply.get("type") == "welcome":
            return ws, reply
        ws.close()
        reply = reply if isinstance(reply, dict) else {}
        code = reply.get("code")
        message = reply.get("message") or f"The server refused the connection ({code})."
        if code in _STOP_ERRORS:
            raise _Stop(message)
        if code == "pending_approval":
            raise _RetryLater(message, APPROVAL_RETRY)
        raise _RetryLater(message)

    def _open(self):
        """Connect to the home address, else the public one."""
        failures = []
        candidates = [("home", self._home, HOME_TIMEOUT)] if self._home else []
        candidates.append(("public", self._server, PUBLIC_TIMEOUT))
        for which, server, timeout in candidates:
            try:
                ws, welcome = self._handshake(server, timeout)
                return ws, welcome, which
            except (_Stop, _RetryLater):
                raise
            except Exception as e:
                # Not only network errors: a proxy setting it can't use or a
                # reply it can't read must not end the connection thread.
                failures.append(f"{server}: {_describe(e)}")
        raise ConnectionError("; ".join(failures))

    def _connected(self, ws, welcome, which):
        with self._lock:
            self._ws = ws
        self.address = which
        self.server_version = str((welcome.get("server") or {}).get("version") or "")
        self.device_label = str((welcome.get("device") or {}).get("label") or "")
        with self._turns:
            self._pacer.set_limits(welcome.get("limits") or {})
        where = self._home if which == "home" else self._server
        self._set_status(f"Connected to {where}" + (" (address at home)" if which == "home" else ""))
        if self.on_connect:
            try:
                self.on_connect(self, None, {}, MQTT_ERR_SUCCESS, None)
            except Exception as e:
                self._log(f"Gaming Status Server: on_connect failed: {e}")

    def _disconnected(self, code):
        with self._lock:
            self._ws = None
            pending, self._pending = self._pending, {}
        for info in pending.values():
            info._finish(False)
        self.address = ""
        if self.on_disconnect:
            try:
                self.on_disconnect(self, None, {}, MQTT_ERR_SUCCESS if self._bye else MQTT_ERR_CONN_LOST, None)
            except Exception as e:
                self._log(f"Gaming Status Server: on_disconnect failed: {e}")

    def _run(self):
        delay = self._min_delay
        while not self._stop.is_set():
            try:
                ws, welcome, which = self._open()
            except _Stop as e:
                self._set_status(str(e), stopped=True)
                return
            except _RetryLater as e:
                wait = e.wait or delay
                delay = min(delay * 2, self._max_delay)
                self._set_status(f"{e} Trying again in {wait} s.")
                self._stop.wait(wait)
                continue
            except ConnectionError as e:
                self._set_status(f"Can't reach the server ({e}). Trying again in {delay} s.")
                self._stop.wait(delay)
                delay = min(delay * 2, self._max_delay)
                continue

            started = time.monotonic()
            try:
                self._connected(ws, welcome, which)
                code = self._serve(ws, which)
            except Exception as e:
                if time.monotonic() - started >= self._max_delay:
                    delay = self._min_delay
                self._drop(ws)
                if self._stop.is_set():
                    return
                # The delay keeps growing if this happens after every connect,
                # so it neither floods the log nor keeps the server busy.
                self._set_status(f"Connection dropped after an error ({type(e).__name__}: {e}). "
                                 f"Trying again in {delay} s.")
                self._stop.wait(delay)
                delay = min(delay * 2, self._max_delay)
                continue
            delay = self._min_delay
            self._disconnected(code)
            if self._stop.is_set():
                return
            if code in _STOP_CODES:
                self._set_status(_STOP_CODES[code], stopped=True)
                return
            self._set_status(f"Connection lost (code {code}). Reconnecting.")
            self._stop.wait(self._min_delay)

    def _drop(self, ws):
        """End a connection that's still open. It may have moved to the address
        at home since ws was opened."""
        current = self._ws
        self._disconnected(None)
        for connection in (current, ws):
            try:
                if connection is not None:
                    connection.close()
            except Exception:
                pass

    def _serve(self, ws, which):
        """Handle messages until the connection closes. Returns its close code."""
        home_answers = 0
        next_check = time.monotonic() + HOME_CHECK_INTERVAL
        while not self._stop.is_set():
            try:
                raw = ws.recv(timeout=1)
            except TimeoutError:
                raw = None
            except ConnectionClosed as e:
                return e.rcvd.code if e.rcvd else None
            if raw is not None:
                self._handle(raw)

            if which == "public" and self._home and time.monotonic() >= next_check:
                next_check = time.monotonic() + HOME_CHECK_INTERVAL
                home_answers = home_answers + 1 if self._home_answers() else 0
                if home_answers >= HOME_CHECKS_NEEDED:
                    home_answers = 0
                    moved = self._move_home(ws)
                    if moved is not None:
                        ws, which = moved, "home"
        return None

    def _home_answers(self):
        try:
            with urllib.request.urlopen(self._home + "/healthz", timeout=HOME_TIMEOUT,
                                        context=ssl_context()) as response:
                return response.status == 200
        except Exception:
            return False

    def _move_home(self, old):
        """Open a connection to the home address; the server then closes the
        public one (4004) without publishing Offline."""
        try:
            new, welcome = self._handshake(self._home, HOME_TIMEOUT)
        except Exception as e:
            self._log(f"Gaming Status Server: couldn't move to the address at home: {_describe(e)}")
            return None
        with self._lock:
            pending, self._pending = self._pending, {}
        for info in pending.values():
            info._finish(False)
        try:
            old.close()
        except Exception:
            pass
        self._connected(new, welcome, "home")
        return new

    def _handle(self, raw):
        try:
            msg = json.loads(raw)
        except ValueError:
            return
        if not isinstance(msg, dict):
            return
        kind = msg.get("type")
        if kind == "ack":
            with self._lock:
                info = self._pending.pop(msg.get("id"), None)
            if info is not None:
                info._finish(True)
                if self.on_publish:
                    try:
                        self.on_publish(self, None, info.mid, MQTT_ERR_SUCCESS, None)
                    except Exception:
                        pass
        elif kind == "error":
            with self._lock:
                info = self._pending.pop(msg.get("id"), None)
            if info is not None:
                info._finish(False)
            self._log(f"Gaming Status Server refused a message: {msg.get('message') or msg.get('code')}")
        elif kind == "message":
            topic = str(msg.get("topic") or "")
            try:
                message = Message(topic, _frame_payload(msg), bool(msg.get("retain", False)))
            except ValueError:
                return
            callback = self._callbacks.get(topic) or self.on_message
            if callback:
                try:
                    callback(self, None, message)
                except Exception as e:
                    self._log(f"Gaming Status Server: handling {topic} failed: {e}")
