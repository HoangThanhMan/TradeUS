"""
The tools as an MCP server, used through the official client.

The first tests connect in memory. The last one starts the real process, because
some clients give up at the first line that is not part of the protocol.
"""

import asyncio
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

pytest.importorskip("mcp", reason="pip install -r requirements-mcp.txt")

from mcp import Client  # noqa: E402

from app import tools  # noqa: E402
from app.mcp_server import server  # noqa: E402

SERVICE = Path(__file__).parents[1]


def call(name, **arguments):
    async def run():
        async with Client(server) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(run())


def test_offers_the_tools_of_the_agent():
    """The same descriptions and arguments, declared once in ``app/tools.py``."""

    async def run():
        async with Client(server) as client:
            return (await client.list_tools()).tools

    listed = asyncio.run(run())

    assert [
        {"name": tool.name, "description": tool.description, "parameters": tool.input_schema}
        for tool in listed
    ] == tools.TOOL_DECLARATIONS
    assert all(tool.annotations.read_only_hint for tool in listed)


def test_returns_what_the_tool_returns(monkeypatch):
    async def snapshot(symbol):
        return {"symbol": symbol, "last_close": 49372.12}

    monkeypatch.setitem(tools.TOOL_REGISTRY, "get_market_snapshot", snapshot)

    result = call("get_market_snapshot", symbol="BTCUSDT")

    assert not result.is_error
    assert result.structured_content == {"symbol": "BTCUSDT", "last_close": 49372.12}
    assert json.loads(result.content[0].text) == result.structured_content


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("get_market_snapshot", {"symbol": "BTCUSDT"}),
        ("get_market_snapshot", {"pair": "BTCUSDT"}),
        ("place_order", {"symbol": "BTCUSDT"}),
    ],
    ids=["the tool crashes", "wrong argument", "no such tool"],
)
def test_a_failure_is_an_answer_and_the_server_lives_on(monkeypatch, name, arguments):
    async def broken(symbol):
        raise RuntimeError("no connection")

    monkeypatch.setitem(tools.TOOL_REGISTRY, "get_market_snapshot", broken)

    async def run():
        async with Client(server) as client:
            result = await client.call_tool(name, arguments)
            return result, await client.list_tools()

    result, listed = asyncio.run(run())

    assert result.is_error
    assert "error" in json.loads(result.content[0].text)
    assert len(listed.tools) == 3


def test_the_real_process_writes_only_the_protocol():
    """
    Read without the official client, which skips lines it does not understand.

    Nothing listens on the port, so the tool also fails and logs a warning.
    """
    requests = [
        {
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        },
        {"method": "notifications/initialized"},
        {
            "id": 2,
            "method": "tools/call",
            "params": {"name": "get_market_snapshot", "arguments": {"symbol": "BTCUSDT"}},
        },
    ]
    process = subprocess.Popen(
        [sys.executable, "-m", "app.mcp_server"],
        cwd=SERVICE,
        env={**os.environ, "PREDICTION_SERVICE_URL": "http://127.0.0.1:9"},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    with process:
        killer = threading.Timer(30, process.kill)
        killer.start()
        for request in requests:
            process.stdin.write(json.dumps({"jsonrpc": "2.0", **request}) + "\n")
        process.stdin.flush()
        lines = [process.stdout.readline(), process.stdout.readline()]
        rest, _ = process.communicate()  # closes its input, which ends the server
        killer.cancel()

    started, called = (json.loads(line) for line in lines)
    assert rest == ""
    assert started["result"]["serverInfo"]["name"] == "tradeus"
    assert called["result"]["isError"]
    assert process.returncode == 0
