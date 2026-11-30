import json
import unittest
from backend.integrations.scoped_mcp import Bridge, connector_contract, LocalAPI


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
    def test_opt_in_governed_admission(self):
        self.bridge=Bridge(self.api,True)
        self.request("initialize")
        self.assertTrue(self.call("kingdom_request_workspace_list",{"request_key":"r1","path":"/etc"})["isError"])
        result=self.call("kingdom_request_workspace_list",{"request_key":"r1"})
        self.assertFalse(result["isError"])
        self.assertEqual(json.loads(result["content"][0]["text"])["status"],"queued")
        self.assertEqual(self.api.calls,[("POST","/tasks",{"prompt":"List the local Kingdom workspace root through the governed connector.","metadata":{"tool":"workspace.list@1.0.0","tool_parameters":{"path":"."},"max_attempts":1},"idempotency_key":"mcp.workspace-list.r1"})])
        self.assertIsNone(self.bridge.handle({"jsonrpc":"2.0","method":"tools/call","params":{"name":"kingdom_request_workspace_list","arguments":{"request_key":"r2"}}}))
        self.assertEqual(len(self.api.calls),1)
    def test_remote_endpoints_denied(self):
        for url in ["http://localhost:8000","http://192.168.1.1:8000","https://127.0.0.1:8000","http://127.0.0.1:8000/path","http://user:password@127.0.0.1:8000"]:
            with self.assertRaises(ValueError): LocalAPI(url,"not-read")
        self.assertEqual(connector_contract()["client_connection"],"unknown")
        self.assertFalse(connector_contract()["browser_control"])
