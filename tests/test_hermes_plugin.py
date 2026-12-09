"""
Unit tests for Padrio Hermes Agent Plugin
"""

import sys
import json
from pathlib import Path

# Add project root to sys.path so hermes_plugin can be imported
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from hermes_plugin.padrio import register, SCHEMAS, HANDLERS


class MockHermesContext:
    def __init__(self):
        self.tools = {}

    def register_tool(self, name, toolset, schema, handler):
        self.tools[name] = {
            "toolset": toolset,
            "schema": schema,
            "handler": handler,
        }


def test_hermes_plugin_registration():
    ctx = MockHermesContext()
    register(ctx)

    assert len(ctx.tools) == len(SCHEMAS)
    assert len(ctx.tools) == 13

    for name, tool_info in ctx.tools.items():
        assert tool_info["toolset"] == "padrio"
        schema = tool_info["schema"]
        assert schema["name"] == name
        assert "description" in schema
        assert schema["parameters"]["type"] == "object"
        assert callable(tool_info["handler"])


def test_hermes_handler_active_window():
    ctx = MockHermesContext()
    register(ctx)

    handler = ctx.tools["padrio_get_active_window"]["handler"]
    result_str = handler({})
    assert isinstance(result_str, str)
    data = json.loads(result_str)
    assert "hwnd" in data
    assert "rect" in data
