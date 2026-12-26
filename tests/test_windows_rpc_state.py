from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from windows_app import rpc


class RpcStateIsolationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        self.ws_a = self.root / "ws-a"
        self.ws_b = self.root / "ws-b"
        self.ws_a.mkdir()
        self.ws_b.mkdir()
        self.enterContext(patch("windows_app.rpc_state.default_workspace", return_value=self.root))
        self.enterContext(patch("windows_app.rpc_state._discover_legacy_accounts", return_value={}))
        self.factory = Mock()
        self.addCleanup(self.factory.assert_not_called)
        self.server_a = rpc.RpcServer(self.factory, self.ws_a)
        self.addCleanup(self.server_a.close)
        self.server_b = rpc.RpcServer(self.factory, self.ws_b)
        self.addCleanup(self.server_b.close)
        self._next_id = 0

    def dispatch(self, server: rpc.RpcServer, method: str, params: dict | None = None) -> dict:
        self._next_id += 1
        req: dict = {"jsonrpc": "2.0", "id": self._next_id, "method": method}
        if params is not None:
            req["params"] = params
        res = server.dispatch(req)
        self.assertEqual(res["jsonrpc"], "2.0")
        self.assertEqual(res["id"], self._next_id)
        return res

    def test_preferences_isolated_and_unknown_fields(self) -> None:
        self.assertEqual(self.dispatch(self.server_a, "ui.get_preferences")["result"]["appearance"], "system")
        self.assertEqual(self.dispatch(self.server_b, "ui.get_preferences")["result"]["appearance"], "system")
        saved = self.dispatch(self.server_a, "ui.save_preferences", {"preferences": {"appearance": "dark"}})
        self.assertIn("result", saved)
        self.assertEqual(self.dispatch(self.server_a, "ui.get_preferences")["result"]["appearance"], "dark")
        self.assertEqual(self.dispatch(self.server_b, "ui.get_preferences")["result"]["appearance"], "system")

        prefs_path = self.ws_a / "ui-preferences.json"
        prefs_path.write_text(json.dumps({"appearance": "light", "existing_extra": "keep"}), encoding="utf-8")
        self.dispatch(self.server_a, "ui.save_preferences", {"preferences": {"appearance": "dark", "injected": "no"}})
        stored = json.loads(prefs_path.read_text(encoding="utf-8"))
        self.assertEqual(stored["appearance"], "dark")
        self.assertEqual(stored["existing_extra"], "keep")
        self.assertNotIn("injected", stored)

    def test_reader_state_isolated_and_invalid_json_fallback(self) -> None:
        saved = self.dispatch(self.server_a, "ui.save_reader_state", {"state": {"last_note": "note-a"}})
        self.assertIn("result", saved)
        self.assertEqual(self.dispatch(self.server_a, "ui.get_reader_state")["result"]["last_note"], "note-a")
        self.assertEqual(self.dispatch(self.server_b, "ui.get_reader_state")["result"]["last_note"], "")

        (self.ws_a / "reader-state.json").write_text("{invalid json", encoding="utf-8")
        self.assertEqual(self.dispatch(self.server_a, "ui.get_reader_state")["result"]["last_note"], "")

    def test_concurrent_position_updates_preserve_other_notes(self) -> None:
        def save(index):
            return self.server_a.dispatch({
                "jsonrpc": "2.0", "id": index, "method": "ui.save_reader_state",
                "params": {"positions": {str(index): index}},
            })

        with ThreadPoolExecutor(max_workers=4) as pool:
            for response in pool.map(save, range(12)):
                self.assertIn("result", response)
        state = self.dispatch(self.server_a, "ui.get_reader_state")["result"]
        self.assertEqual(state["positions"], {str(i): i for i in range(12)})

    def test_accounts_shared_across_workspaces(self) -> None:
        created = self.dispatch(self.server_a, "accounts.create", {"name": "Second"})["result"]
        account_id = created["id"]
        self.assertTrue(account_id)
        list_a = self.dispatch(self.server_a, "accounts.list")["result"]
        list_b = self.dispatch(self.server_b, "accounts.list")["result"]
        self.assertEqual(list_a["current"], str(self.ws_a))
        self.assertEqual(list_b["current"], str(self.ws_b))
        self.assertIn(account_id, {item["id"] for item in list_a["accounts"]})
        self.assertIn(account_id, {item["id"] for item in list_b["accounts"]})

    def test_invalid_non_object_updates_return_invalid_params(self) -> None:
        prefs_err = self.dispatch(self.server_a, "ui.save_preferences", {"preferences": ["dark"]})
        state_err = self.dispatch(self.server_a, "ui.save_reader_state", {"state": "bad"})
        self.assertEqual(prefs_err["error"]["code"], -32602)
        self.assertEqual(state_err["error"]["code"], -32602)


if __name__ == "__main__":
    unittest.main()
