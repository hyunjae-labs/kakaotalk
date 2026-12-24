"""What the documents tell Claude and the user to do has to exist."""

import pathlib
import re
import subprocess
import sys

import kakaotalk

PLUGIN = pathlib.Path(__file__).parents[1]
SKILL = (PLUGIN / "skills/kakaotalk/SKILL.md").read_text()


def usage(command):
    return subprocess.run(
        [sys.executable, kakaotalk.__file__, command, "--help"], capture_output=True, text=True
    ).stdout


def test_the_skill_names_only_commands_and_options_that_exist():
    commands = set(re.findall(r"^([a-z]+)", kakaotalk.__doc__, re.M))
    assert set(re.findall(r"kakao ([a-z]+)", SKILL)) == commands  # nor is there one that Claude does not hear of
    options = set(re.findall(r"--[a-z]+(?:-[a-z]+)*", "".join(usage(c) for c in commands)))
    assert set(re.findall(r"--[a-z]+(?:-[a-z]+)*", SKILL)) - {"--install"} <= options  # that is xcode-select's


def test_who_removed_the_plugin_already_finds_the_right_lines_in_the_readme():
    for name in ("README.md", "README.ko.md"):
        text = (PLUGIN / name).read_text()
        for line in (
            "launchctl bootout gui/$(id -u)/com.hyunjae-labs.kakaotalk",
            "rm -rf ~/Library/LaunchAgents/com.hyunjae-labs.kakaotalk.plist ~/.local/share/kakaotalk/app",
        ):
            assert line in text, name
