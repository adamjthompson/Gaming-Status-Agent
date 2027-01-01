"""What the two agents are meant to do alike."""

import filecmp
from unittest.mock import MagicMock

import gsa_linux
import gsa_tracker
import pytest
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.reasoncodes import ReasonCode

from conftest import ROOT

both = pytest.mark.parametrize("agent", [gsa_tracker, gsa_linux],
                               ids=["windows", "linux"])


@pytest.mark.parametrize("name", ["gsa_server.py", "gsa_emulators.py", "gsa_epic.py"])
def test_shared_files_are_the_same(name):
    assert filecmp.cmp(ROOT / "windows" / name, ROOT / "linux" / name, shallow=False)


@both
@pytest.mark.parametrize(("latest", "current", "newer"), [
    ("1.7.6", "1.7.5", True),
    ("1.7.10", "1.7.9", True),
    ("2.0.0", "1.99.99", True),
    ("1.7.5", "1.7.5", False),
    ("1.7.5", "1.7.10", False),
    ("", "1.7.5", False),
    (None, "1.7.5", False),
    ("1.8.0-beta", "1.7.5", False),
])
def test_is_newer(agent, latest, current, newer):
    assert agent._is_newer(latest, current) is newer


@both
@pytest.mark.parametrize(("name", "title"), [
    ("Super Metroid (USA)", "Super Metroid"),
    ("Legend of Zelda, The - Ocarina of Time (USA) (Rev 2)",
     "The Legend of Zelda - Ocarina of Time"),
    ("Chrono_Trigger.sfc", "Chrono Trigger"),
    ("roms.zip#Metroid Prime (USA).iso", "Metroid Prime"),
    ("C:\\Games\\Okami [!].iso", "Okami"),
    ("(USA)", "(USA)"),
    ("", ""),
])
def test_clean_rom_title(agent, name, title):
    assert agent.clean_rom_title(name) == title


@both
@pytest.mark.parametrize(("title", "browser"), [
    ("Celeste - Google Chrome", True),
    ("Celeste \u2014 Mozilla Firefox", True),
    ("Celeste - Mozilla Firefox", True),
    ("Celeste and 2 more pages - Personal - Microsoft\u200b Edge", True),
    ("#general | Friends - Discord", True),
    ("Celeste", False),
    ("Google Chrome Dinosaur", False),
])
def test_is_browser_title(agent, title, browser):
    assert agent.is_browser_title(title) is browser


# --- A login the MQTT broker refuses ---
@pytest.fixture
def refused(monkeypatch):
    """Connects an agent with the broker's answer, at a time of the test's
    choosing. Returns the notifications shown so far."""
    shown = []

    def connect(agent, answer, at=0.0, visible=True):
        monkeypatch.setattr(agent.time, "monotonic", lambda: at)
        monkeypatch.setattr(agent, "notify", lambda message: visible and not shown.append(message))
        agent._on_connect(MagicMock(), None, {}, answer, None)
        return shown

    for agent in (gsa_tracker, gsa_linux):
        monkeypatch.setitem(agent.CONFIG, "CONNECTION", "mqtt")
        monkeypatch.setattr(agent, "REFUSAL", dict(agent.REFUSAL))
        agent._reset_refusal()
        client = MagicMock()
        client.is_connected.return_value = False
        monkeypatch.setattr(agent, "client", client)
    return connect


def paho_answer(name):
    return ReasonCode(PacketTypes.CONNACK, name)


@both
@pytest.mark.parametrize("answer", [paho_answer("Not authorized"),
                                    paho_answer("Bad user name or password"), 4, 5], ids=str)
def test_a_refused_login_is_notified_once(agent, refused, answer):
    assert not refused(agent, answer, at=0)
    refused(agent, answer, at=agent.REFUSED_GRACE)
    assert refused(agent, answer, at=9999) == [agent.LOGIN_REFUSED_NOTICE]


@both
def test_a_notification_that_couldnt_be_shown_is_tried_again(agent, refused):
    refused(agent, 5, at=0)
    assert not refused(agent, 5, at=10, visible=False)
    assert len(refused(agent, 5, at=20)) == 1


@both
def test_a_login_that_worked_gets_time_to_work_again(agent, refused):
    refused(agent, 0)
    refused(agent, 5, at=1000)
    assert not refused(agent, 5, at=1000 + agent.REFUSED_GRACE_ONCE_WORKED - 1)
    assert len(refused(agent, 5, at=1000 + agent.REFUSED_GRACE_ONCE_WORKED)) == 1


@both
def test_connecting_forgets_the_refusal(agent, refused):
    refused(agent, 5)
    assert agent.REFUSAL["reason"] == "the broker refused the login: not authorized"
    refused(agent, 0)
    assert agent.REFUSAL["reason"] == ""


@both
def test_other_refusals_arent_blamed_on_the_login(agent, refused):
    refused(agent, paho_answer("Server unavailable"), at=0)
    assert not refused(agent, paho_answer("Server unavailable"), at=9999)
    assert agent.REFUSAL["reason"] == "the broker refused the connection: Server unavailable"


@both
def test_diagnostics_say_why_the_broker_refused(agent, refused):
    refused(agent, 5)
    line = next(line for line in agent.build_diagnostic_report().splitlines()
                if line.strip().startswith(("MQTT connected", "MQTT:")))
    assert line.endswith("(the broker refused the login: not authorized)")


@both
def test_a_client_that_never_connected_is_stopped_too(agent, refused, monkeypatch):
    # Or it keeps trying the old login after the new one is saved.
    client = agent.client
    client.publish.return_value.wait_for_publish.side_effect = RuntimeError("not connected")
    for name in ("observer", "custom_tracker", "ubisoft_reporter", "poller"):
        monkeypatch.setattr(agent, name, None, raising=False)
    agent.stop_services()
    client.loop_stop.assert_called_once()
    client.disconnect.assert_called_once()
    assert agent.client is None


# --- Editing Custom Games ---
@pytest.fixture(params=[gsa_tracker, gsa_linux], ids=["windows", "linux"])
def rules(request, monkeypatch):
    agent = request.param
    monkeypatch.setitem(agent.CONFIG, "CUSTOM_GAMES", [{"title": "A"}, {"title": "B"}, {"title": "C"}])
    return agent


def test_an_edited_rule_keeps_its_place(rules, monkeypatch):
    saved = []
    monkeypatch.setattr(rules, "save_config",
                        lambda: saved.append([g["title"] for g in rules.CONFIG["CUSTOM_GAMES"]]) or True)
    assert rules.change_custom_games(lambda games: games.__setitem__(1, {"title": "New"}))
    assert saved == [["A", "New", "C"]]


def test_a_rule_that_couldnt_be_saved_is_put_back(rules, monkeypatch):
    monkeypatch.setattr(rules, "save_config", lambda: False)
    before = rules.CONFIG["CUSTOM_GAMES"]
    assert not rules.change_custom_games(lambda games: games.pop(0))
    assert rules.CONFIG["CUSTOM_GAMES"] is before
    assert [g["title"] for g in before] == ["A", "B", "C"]


@pytest.mark.parametrize("agent, rule, shown", [
    (gsa_tracker, {"title": "Old", "exe": "old.exe"}, ("Old", "Executable (.exe)", "old.exe", "Starts With")),
    (gsa_tracker, {"title": "Old", "window": "Old Game", "match": "Contains"},
     ("Old", "Window Title", "Old Game", "Contains")),
    (gsa_tracker, {"title": 2048, "type": "Window Title", "target": 2048, "match": "Exact Match"},
     ("2048", "Window Title", "2048", "Exact Match")),
    (gsa_linux, {"title": "Celeste", "type": "Executable (.exe)", "target": "Celeste.exe"},
     ("Celeste", "Process Name", "Celeste.exe", "Starts With")),
    (gsa_linux, {"title": "Celeste", "type": "Window Title", "target": "Celeste", "match": "Contains"},
     ("Celeste", "Window Title", "Celeste", "Contains")),
])
def test_every_kind_of_rule_opens_for_editing(agent, rule, shown):
    fields = agent.custom_game_rule(rule)
    assert tuple(fields[key] for key in ("title", "type", "target", "match")) == shown
    assert fields["type"] in agent.CUSTOM_TYPES
    assert fields["match"] in agent.CUSTOM_MATCHES
