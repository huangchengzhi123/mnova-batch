"""Standard I/O integration tests with the optional official Python MCP SDK."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from mcp_server import build_server, scope
from preview import synthetic

SDK = importlib.util.find_spec("mcp") is not None


class Scoping(unittest.TestCase):
    def test_path_boundaries(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "sub").mkdir()
            self.assertEqual(scope(root, "sub"), root / "sub")
            for name in (
                "..",
                "../sub",
                "C:/a",
                "sub//x",
                "sub:ADS",
                "/tmp",
                "\\\\other\\path",
                "sub/../sub",
            ):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    scope(root, name)
            with self.assertRaises(ValueError):
                scope(root, "sub", run=True)


@unittest.skipUnless(SDK, "Optional MCP SDK not installed")
class ServerIntegration(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.inputs = root / "spectra"
        self.outputs = root / "reports"
        self.outputs.mkdir()
        synthetic(self.inputs)

    async def test_native_registration_is_explicit(self):
        with self.assertRaises(ValueError):
            build_server(self.inputs, self.outputs, allow_run=True)
        with self.assertRaises(ValueError):
            build_server(self.inputs, self.inputs)
        server = build_server(
            self.inputs, self.outputs, allow_run=True, binary=Path(sys.executable)
        )
        tools = await server.list_tools()
        self.assertIn("mnova_run", {t.name for t in tools})
        self.assertTrue(all("binary" not in t.inputSchema["properties"] for t in tools))

    async def test_real_stdio_session(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        params = StdioServerParameters(
            command=sys.executable,
            args=[
                "-B",
                str(ROOT / "scripts" / "mcp_server.py"),
                "--input-root",
                str(self.inputs),
                "--output-root",
                str(self.outputs),
            ],
        )
        async with (
            stdio_client(params) as (reader, writer),
            ClientSession(reader, writer) as client,
        ):
            await client.initialize()
            names = {i.name for i in (await client.list_tools()).tools}
            self.assertEqual(
                names, {"mnova_scan", "mnova_plan", "mnova_status", "mnova_preview", "mnova_verify"}
            )

            async def call(name, **args):
                result = await client.call_tool(name, args)
                self.assertFalse(result.isError, str(result.content)[:240])
                return result.structuredContent or json.loads(result.content[0].text)

            scan = await call("mnova_scan", path=".")
            self.assertEqual(scan["selected"], 2)
            rejected = await client.call_tool("mnova_scan", {"path": "../reports"})
            self.assertTrue(rejected.isError)
            preview = await call("mnova_preview", include="A*")
            self.assertTrue(preview["ok"])
            self.assertTrue((self.outputs / preview["report"]).is_file())
            self.assertEqual(
                (await call("mnova_verify", run_id=preview["run_id"]))["counts"], {"preview": 1}
            )
            plan = await call("mnova_plan")
            self.assertEqual(plan["counts"], {"planned": 2})
            self.assertTrue(plan["prepared"])
            self.assertFalse(plan["ok"])
            self.assertFalse((self.outputs / plan["run_id"] / "started.json").exists())


if __name__ == "__main__":
    unittest.main()
