"""MCP stdio handshake smoke test: spawns the real server subprocess over
stdio, initializes a client session, and checks the tool list. No QEMU
needed - this only exercises the MCP transport/registration, never boots a VM.
"""

import sys

import pytest

pytest.importorskip("mcp")

from mcp import ClientSession  # noqa: E402
from mcp.client.stdio import StdioServerParameters, stdio_client  # noqa: E402

EXPECTED_TOOLS = {
    "qemu_boot",
    "qemu_version",
    "qemu_machines",
    "qemu_cpu_models",
    "qemu_disk_create",
    "qemu_disk_resize",
    "qemu_screenshot",
    "qemu_type",
    "qemu_key",
    "qemu_mouse",
    "qemu_pause",
    "qemu_resume",
    "qemu_snapshot_save",
    "qemu_snapshot_load",
    "qemu_snapshot_delete",
    "qemu_snapshot_list",
    "qemu_change_media",
    "qemu_serial",
    "qemu_serial_send",
    "qemu_inspect",
    "qemu_wait_serial",
    "qemu_wait_screen",
    "qemu_list",
    "qemu_stop",
    "qemu_qmp",
}


@pytest.mark.anyio
async def test_stdio_handshake_lists_expected_tools():
    params = StdioServerParameters(command=sys.executable, args=["-m", "qemu_mcp"])
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        init_result = await session.initialize()
        assert init_result.server_info.name == "qemu"

        tools = await session.list_tools()
        names = {t.name for t in tools.tools}
        assert names == EXPECTED_TOOLS, (
            f"missing: {EXPECTED_TOOLS - names}, unexpected: {names - EXPECTED_TOOLS}"
        )

        templates = await session.list_resource_templates()
        assert {t.uri_template for t in templates.resource_templates} == {
            "serial://{name}",
            "screenshot://{name}",
        }


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_instructive_errors_reach_the_agent():
    """MCPServer hides any exception that isn't a ToolError behind a generic
    "Error executing tool X" - so the guidance in our errors ("no VM named",
    "Found on this system: ...") must be converted to survive the trip."""
    params = StdioServerParameters(command=sys.executable, args=["-m", "qemu_mcp"])
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()

        result = await session.call_tool("qemu_stop", {"name": "nope"})
        assert result.is_error
        assert result.content[0].text.endswith("no VM named 'nope'")

        result = await session.call_tool("qemu_boot", {"name": "a/b", "kernel": "x"})
        assert result.is_error and "invalid VM name 'a/b'" in result.content[0].text
