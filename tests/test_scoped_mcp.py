import json
import unittest
from backend.integrations.scoped_mcp import Bridge, connector_contract, LocalAPI, VERSION, parse_line


class FixtureAPI:
    def __init__(self): self.calls = []
    def call(self, method, path, payload=None):
        self.calls.append((method, path, payload))
        if path == "/status": return {"running": True, "version": "v1TAS", "secret": "DO_NOT_RETURN"}
        return {"id": "task-1", "status": "queued", "prompt": "DO_NOT_RETURN"}


class TestScopedMCP(unittest.TestCase):
    def setUp(self):
        self.api = FixtureAPI()
        self.bridge = Bridge(self.api)
    def request(self, method, params=None):
        if method == "initialize" and params is None:
            params = {"protocolVersion": VERSION, "capabilities": {},
                      "clientInfo": {"name": "fixture-client", "version": "1.0"}}
        return self.bridge.handle({"jsonrpc":"2.0","id":1,"method":method,"params":params or {}})
    def call(self, name, args=None):
        return self.request("tools/call", {"name":name,"arguments":args or {}})["result"]
    def test_read_only_and_projection(self):
        self.assertIn("error", self.request("tools/list"))
        self.request("initialize")
        self.assertEqual(len(self.request("tools/list")["result"]["tools"]),2)
        self.assertFalse(self.call("kingdom_status")["isError"])
        self.assertNotIn("DO_NOT_RETURN",json.dumps(self.call("kingdom_status")))
        self.assertFalse(self.call("kingdom_task_status",{"task_id":"task-1"})["isError"])
        self.assertTrue(self.call("kingdom_task_status",{"task_id":"../secret"})["isError"])
        self.assertTrue(self.call("kingdom_request_workspace_list",{"request_key":"r1"})["isError"])
        self.assertTrue(self.call("computer.input",{"text":"unsafe"})["isError"])
        self.assertEqual(len(self.api.calls),3)
    def test_mutations_disabled_even_with_legacy_opt_in(self):
        with self.assertRaises(ValueError):
            Bridge(self.api,True)
        self.request("initialize")
        for name in ("kingdom_request_workspace_list","computer.input","process.run","approve","record_memory"):
            self.assertTrue(self.call(name,{"request_key":"r1"})["isError"])
        self.assertIsNone(self.bridge.handle({"jsonrpc":"2.0","method":"tools/call","params":{"name":"kingdom_request_workspace_list","arguments":{"request_key":"r2"}}}))
        self.assertEqual(self.api.calls,[])
        self.assertEqual(connector_contract()["optional_task_tools"],[])

    @unittest.skipUnless(__import__("os").name == "posix", "POSIX credential checks")
    def test_credential_files_reject_symlink_fifo_hardlink_and_public_permissions(self):
        import os
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            token=root/"token"
            token.write_text("x"*48)
            token.chmod(0o644)
            with self.assertRaises(ValueError): LocalAPI("http://127.0.0.1:8000",token)
            token.chmod(0o600)
            link=root/"link"
            link.symlink_to(token)
            with self.assertRaises(OSError): LocalAPI("http://127.0.0.1:8000",link)
            fifo=root/"fifo"
            os.mkfifo(fifo,0o600)
            with self.assertRaises(ValueError): LocalAPI("http://127.0.0.1:8000",fifo)
            hard=root/"hard"
            os.link(token,hard)
            with self.assertRaises(ValueError): LocalAPI("http://127.0.0.1:8000",token)
            hard.unlink()
            api=LocalAPI("http://127.0.0.1:8000",token)
            for path in ("/tasks","/security/approvals/example/approve","/start"):
                with self.assertRaises(ValueError): api.call("POST",path,{})

    def test_remote_endpoints_denied(self):
        for url in ["http://localhost:8000","http://192.168.1.1:8000","https://127.0.0.1:8000","http://127.0.0.1:8000/path","http://user:password@127.0.0.1:8000"]:
            with self.assertRaises(ValueError): LocalAPI(url,"not-read")
        self.assertEqual(connector_contract()["client_connection"],"unknown")
        self.assertFalse(connector_contract()["browser_control"])


    def test_initialize_requires_supported_protocol_and_client_metadata(self):
        bridge = Bridge(self.api)
        bad = bridge.handle({"jsonrpc":"2.0","id":1,"method":"initialize","params":{
            "protocolVersion":"2024-11-05","capabilities":{},
            "clientInfo":{"name":"fixture","version":"1.0"}}})
        self.assertIn("error", bad)
        self.assertFalse(bridge.initialized)
        missing = bridge.handle({"jsonrpc":"2.0","id":2,"method":"initialize","params":{
            "protocolVersion":VERSION,"capabilities":{}}})
        self.assertIn("error", missing)
        self.assertFalse(bridge.initialized)

    def test_shutdown_then_exit_stops_accepting_tools(self):
        self.request("initialize")
        shutdown = self.request("shutdown")
        self.assertEqual(shutdown["result"], {})
        self.assertTrue(self.bridge.shutdown_requested)
        rejected = self.request("tools/list")
        self.assertIn("error", rejected)
        self.assertIsNone(self.bridge.handle({"jsonrpc":"2.0","method":"notifications/exit"}))
        self.assertTrue(self.bridge.exiting)

    def test_deeply_nested_stdio_json_is_reported_as_parse_error(self):
        self.request("initialize")
        raw = '{"jsonrpc":"2.0","id":1,"method":"ping","params":' + ('[' * 10000) + '0' + (']' * 10000) + '}'
        answer = parse_line(raw, self.bridge)
        self.assertEqual(answer["error"]["code"], -32700)
