"""What the two agents are meant to do alike."""

import filecmp

import gsa_linux
import gsa_tracker
import pytest

from conftest import ROOT

both = pytest.mark.parametrize("agent", [gsa_tracker, gsa_linux],
                               ids=["windows", "linux"])


@pytest.mark.parametrize("name", ["gsa_server.py", "gsa_emulators.py"])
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
