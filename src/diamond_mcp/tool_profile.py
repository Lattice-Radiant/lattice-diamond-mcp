# Copyright(c) 2026 Lattice Semiconductor Corporation. All rights reserved. DO NOT DISTRIBUTE.
# Subject to the terms of the AI Solutions Software License Agreement
"""Tool profiles: serve a subset of the tools, so a client carries fewer definitions.

Every tool of a server is listed in ``tools/list`` and a client that does not defer tools carries
all of them in every request; VS Code allows at most 128 enabled tools per chat request in total,
across all servers. ``LATTICE_TOOL_PROFILE=core`` serves only the tools a profile file names for
this server; the rest are not registered at all.

Environment (all read once, at start-up):

``LATTICE_TOOL_PROFILE``       ``full`` (unset: serve everything) or the name of a profile in the file.
``LATTICE_TOOL_PROFILE_FILE``  the JSON file (the bundle's ``tool_profiles.json``, set by its launchers).
``LATTICE_TOOL_GROUPS``        comma-separated groups of the file to add on top of the profile
                               (for example ``authoring,simulation``).
``LATTICE_TOOL_EXTRA``         comma-separated tool names or ``fnmatch`` globs to add.

File shape: ``{"always": {server: [names]}, "profiles": {profile: {server: [names]}},
"groups": {group: {server: [names]}}}``. A name in ``always`` is served in every profile.

The mechanism fails open: an unset or unknown profile, an unreadable file or a server the file does
not mention serves every tool (with a warning on stderr where something was asked for and could not be
done), never none. This module is the shared one with one change for a server that keeps no tool in the core profile
(``lattice-diamond-mcp``, ``design-migrate``: their tools are all in groups): a server the profile file lists
with an empty list serves no tool until a group or an extra names some, instead of every tool. A profile that
matches nothing for any other reason still serves everything.
"""

from __future__ import annotations

import fnmatch
import json
import os
import sys
from typing import Dict, Iterable, List, Mapping, Optional, Set

ENV_PROFILE = "LATTICE_TOOL_PROFILE"
ENV_FILE = "LATTICE_TOOL_PROFILE_FILE"
ENV_GROUPS = "LATTICE_TOOL_GROUPS"
ENV_EXTRA = "LATTICE_TOOL_EXTRA"


def _split(value: Optional[str]) -> List[str]:
    return [p.strip() for p in (value or "").split(",") if p.strip()]


def _warn(server_name: str, message: str) -> None:
    print(f"[{server_name}] tool profile: {message}", file=sys.stderr)


def _matching(patterns: Iterable[str], available: Iterable[str]) -> Set[str]:
    names = list(available)
    hit: Set[str] = set()
    for pattern in patterns:
        hit.update(n for n in names if fnmatch.fnmatchcase(n, pattern))
    return hit


def select(server_name: str, available: Iterable[str], env: Optional[Mapping[str, str]] = None) -> Optional[Set[str]]:
    """The tool names to serve, or ``None`` to serve everything.

    ``available`` is the names the server registered. Returns an empty set only for a server the profile file
    lists with an empty list (see the module docstring); any other profile that would hide every tool is
    treated as an error and serves everything."""
    env = os.environ if env is None else env
    profile = (env.get(ENV_PROFILE) or "").strip().lower()
    if not profile or profile == "full":
        return None
    names = list(available)
    path = (env.get(ENV_FILE) or "").strip()
    if not path:
        _warn(server_name, f"{ENV_PROFILE}={profile} but {ENV_FILE} is not set; serving every tool")
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        _warn(server_name, f"cannot read {path} ({exc}); serving every tool")
        return None
    profiles: Dict[str, Dict[str, List[str]]] = data.get("profiles") or {}
    if profile not in profiles:
        _warn(server_name, f"unknown profile {profile!r} (the file has {', '.join(sorted(profiles)) or 'none'}); serving every tool")
        return None
    if server_name not in profiles[profile]:
        return None  # a server the file does not describe is served in full
    entry = profiles[profile][server_name]
    keep = _matching(entry, names)
    keep |= _matching((data.get("always") or {}).get(server_name, []), names)
    groups = data.get("groups") or {}
    for group in _split(env.get(ENV_GROUPS)):
        if group not in groups:
            _warn(server_name, f"unknown group {group!r} (the file has {', '.join(sorted(groups)) or 'none'}); ignored")
            continue
        keep |= _matching(groups[group].get(server_name, []), names)
    keep |= _matching(_split(env.get(ENV_EXTRA)), names)
    if not keep:
        if not entry and not (data.get("always") or {}).get(server_name):
            return set()  # listed with an empty list on purpose: every tool of this server is in a group
        _warn(server_name, f"profile {profile!r} matches none of this server's tools; serving every tool")
        return None
    return keep


def apply(server, server_name: str, env: Optional[Mapping[str, str]] = None) -> Dict[str, object]:
    """Remove the tools outside the selected profile from ``server`` (a FastMCP) and return
    ``{"profile": ..., "served": n, "hidden": [names]}`` (``hidden`` empty when everything is served).

    When tools are hidden, a sentence is appended to the server's instructions saying so."""
    env = os.environ if env is None else env
    tools = getattr(getattr(server, "_tool_manager", None), "_tools", None)
    if not isinstance(tools, dict):
        # a library version whose server keeps its tools elsewhere (mcp 2.x renamed the class): serve everything
        if (env.get(ENV_PROFILE) or "").strip().lower() not in ("", "full"):
            _warn(server_name, "this mcp library version does not expose its tool registry; serving every tool")
        return {"profile": "full", "served": 0, "hidden": []}
    keep = select(server_name, tools.keys(), env)
    if keep is None:
        return {"profile": "full", "served": len(tools), "hidden": []}
    hidden = sorted(n for n in tools if n not in keep)
    for name in hidden:
        tools.pop(name, None)
    profile = (env.get(ENV_PROFILE) or "").strip().lower()
    if hidden:
        _warn(server_name, f"profile {profile}: {len(tools)} tools served, {len(hidden)} hidden")
        note = (f"This server runs the {profile!r} tool profile: {len(hidden)} of its {len(tools) + len(hidden)} tools are "
                f"not registered. If a task needs one that is missing, tell the user it can be enabled with "
                f"{ENV_GROUPS} or {ENV_EXTRA}, or with {ENV_PROFILE}=full.")
        low = server._mcp_server
        low.instructions = ((low.instructions + "\n\n") if low.instructions else "") + note
    return {"profile": profile, "served": len(tools), "hidden": hidden}
