"""Keep the distributed Skill aligned with the live MCP catalog."""

import re

import yaml
from test_m6_mcp import ROOT, _exchange
from test_m6_mcp import mcp_process as mcp_process


def test_agent_skill_frontmatter_and_reference_match_live_tools(mcp_process):
    skill_dir = ROOT / "skills/ai-radar"
    skill = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    start, frontmatter, instructions = skill.split("---", 2)
    assert start == ""
    metadata = yaml.safe_load(frontmatter)
    assert metadata["name"] == skill_dir.name
    assert 0 < len(metadata["description"]) <= 1024
    assert "references/mcp-tools.md" in instructions
    reference = (skill_dir / "references/mcp-tools.md").read_text(encoding="utf-8")

    (reply,) = _exchange(mcp_process(), [{"jsonrpc": "2.0", "id": 2, "method": "tools/list"}])
    catalog = {tool["name"] for tool in reply["result"]["tools"]}
    tool_name = r"`((?:get|compare|search|query)_[a-z_]+)`"
    assert set(re.findall(tool_name, instructions)) == catalog
    assert set(re.findall(tool_name, reference)) == catalog
