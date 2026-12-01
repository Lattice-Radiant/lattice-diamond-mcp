"""Tests for the tool profile: LATTICE_TOOL_PROFILE, LATTICE_TOOL_GROUPS and LATTICE_TOOL_EXTRA."""

import asyncio
import json

import pytest
from mcp.server.fastmcp import FastMCP

from diamond_mcp import tool_profile

NAME = "lattice-diamond-mcp"
TOOLS = ["start_diamond", "stop_diamond", "diamond_run_map", "diamond_run_par", "get_timing_summary"]

# The shape of the bundle's tool_profiles.json for this server: no tool in core, every tool in a group.
PROFILE = {
    "always": {},
    "profiles": {"core": {NAME: [], "another-server": ["x"]}},
    "groups": {
        "setup": {NAME: ["start_diamond", "stop_diamond"]},
        "flow": {NAME: ["diamond_run_*"]},
        "reports": {NAME: ["get_timing_summary"]},
    },
}


@pytest.fixture
def profile_file(tmp_path):
    path = tmp_path / "tool_profiles.json"
    path.write_text(json.dumps(PROFILE), encoding="utf-8")
    return str(path)


def env(profile_file, **extra):
    base = {"LATTICE_TOOL_PROFILE": "core", "LATTICE_TOOL_PROFILE_FILE": profile_file}
    base.update(extra)
    return base


def test_without_a_profile_every_tool_is_served(profile_file):
    assert tool_profile.select(NAME, TOOLS, {}) is None
    assert tool_profile.select(NAME, TOOLS, {"LATTICE_TOOL_PROFILE": "full"}) is None


def test_an_empty_core_entry_serves_no_tool(profile_file):
    assert tool_profile.select(NAME, TOOLS, env(profile_file)) == set()


def test_a_group_adds_its_tools(profile_file):
    assert tool_profile.select(NAME, TOOLS, env(profile_file, LATTICE_TOOL_GROUPS="flow")) == {"diamond_run_map", "diamond_run_par"}
    both = tool_profile.select(NAME, TOOLS, env(profile_file, LATTICE_TOOL_GROUPS="setup, reports"))
    assert both == {"start_diamond", "stop_diamond", "get_timing_summary"}


def test_extra_names_a_tool_or_a_glob(profile_file):
    assert tool_profile.select(NAME, TOOLS, env(profile_file, LATTICE_TOOL_EXTRA="stop_diamond")) == {"stop_diamond"}
    assert tool_profile.select(NAME, TOOLS, env(profile_file, LATTICE_TOOL_EXTRA="diamond_run_*")) == {"diamond_run_map", "diamond_run_par"}


def test_an_unknown_group_is_ignored(profile_file):
    assert tool_profile.select(NAME, TOOLS, env(profile_file, LATTICE_TOOL_GROUPS="nope")) == set()


def test_misconfiguration_serves_every_tool(profile_file, tmp_path):
    assert tool_profile.select(NAME, TOOLS, env(profile_file, LATTICE_TOOL_PROFILE="nope")) is None       # unknown profile
    assert tool_profile.select(NAME, TOOLS, env(str(tmp_path / "missing.json"))) is None                    # unreadable file
    assert tool_profile.select(NAME, TOOLS, {"LATTICE_TOOL_PROFILE": "core"}) is None                       # no file named
    assert tool_profile.select("another-server-not-listed", TOOLS, env(profile_file)) is None               # server not in the file


def test_a_non_empty_profile_that_matches_nothing_fails_open(tmp_path):
    path = tmp_path / "p.json"
    path.write_text(json.dumps({"profiles": {"core": {NAME: ["no_such_tool"]}}}), encoding="utf-8")
    assert tool_profile.select(NAME, TOOLS, {"LATTICE_TOOL_PROFILE": "core", "LATTICE_TOOL_PROFILE_FILE": str(path)}) is None


def test_apply_removes_the_tools_outside_the_profile(profile_file):
    server = FastMCP("profile-test")
    for tool in TOOLS:
        server.tool(name=tool)(lambda: "ok")
    result = tool_profile.apply(server, NAME, env(profile_file, LATTICE_TOOL_GROUPS="reports"))
    assert {t.name for t in asyncio.run(server.list_tools())} == {"get_timing_summary"}
    assert result["served"] == 1 and len(result["hidden"]) == 4
    assert "tool profile" in server._mcp_server.instructions


def test_apply_with_no_profile_changes_nothing(profile_file):
    server = FastMCP("profile-test")
    for tool in TOOLS:
        server.tool(name=tool)(lambda: "ok")
    result = tool_profile.apply(server, NAME, {})
    assert result == {"profile": "full", "served": len(TOOLS), "hidden": []}
    assert {t.name for t in asyncio.run(server.list_tools())} == set(TOOLS)
