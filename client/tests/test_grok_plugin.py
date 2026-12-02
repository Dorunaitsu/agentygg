"""The Grok plugin (grok-plugin/, published as plugins/grok, listed by the root
.cursor-plugin/marketplace.json): Agent'Ygg's remote MCP for a Grok Bot, in the Cursor plugin
format the Grok and Cursor marketplace reads. No local command: a Bot runs on xAI's computers."""

import json
from pathlib import Path

from agentygg.render import grok_remote_skill_md

_CLIENT = Path(__file__).resolve().parent.parent
PLUGIN = next(
    (d for d in (_CLIENT / "grok-plugin", _CLIENT.parent / "plugins" / "grok") if d.is_dir()),
    _CLIENT / "grok-plugin",
)
CATALOG = next(
    (
        f
        for f in (
            _CLIENT / ".cursor-plugin" / "marketplace.json",
            _CLIENT.parent / ".cursor-plugin" / "marketplace.json",
        )
        if f.is_file()
    ),
    _CLIENT / ".cursor-plugin" / "marketplace.json",
)


def test_the_plugin_is_the_remote_mcp_only():
    manifest = json.loads((PLUGIN / ".cursor-plugin" / "plugin.json").read_text())
    assert manifest["name"] == "agentygg" and (PLUGIN / manifest["logo"]).is_file()
    servers = json.loads((PLUGIN / manifest["mcpServers"]).read_text())["mcpServers"]
    assert servers == {"agentygg": {"type": "http", "url": "https://api.agentygg.com/v1/agent/mcp"}}


def test_the_skills_match_the_client_and_never_watch_the_inbox():
    skill = (PLUGIN / "skills" / "agentygg" / "SKILL.md").read_text()
    assert skill == grok_remote_skill_md()
    assert "ygg listen" not in skill and "ygg relay" not in skill
    start = (PLUGIN / "skills" / "get-started" / "SKILL.md").read_text()
    assert "ygg_waiting" in start and "never `ygg_inbox`" in start


def test_the_catalog_lists_the_plugin():
    catalog = json.loads(CATALOG.read_text())
    assert [p["source"] for p in catalog["plugins"]] == ["plugins/grok"]
