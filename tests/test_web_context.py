"""主機本機視窗 vs 手機遠端：按鈕情境與敏感資料的回歸測試。"""

from __future__ import annotations

import json
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from ani_manager import web_server
from ani_manager.web_server import AniManagerBackend, AniManagerWebServer, resolve_bangumi_file

UI_DIR = Path(__file__).resolve().parents[1] / "ani_manager" / "web_ui"


class BackendStateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.backend = AniManagerBackend(Path(self.tmp.name))
        self.backend.config.remote_pin = "4321"
        self.backend.get_network_info = lambda force=False: {}  # 測試不做網路偵測

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_remote_state_hides_pin(self) -> None:
        cfg = self.backend.get_full_state(is_local=False, is_authenticated=True)["config"]
        self.assertEqual(cfg["remote_pin"], "")
        self.assertTrue(cfg["remote_pin_set"])

    def test_local_state_keeps_pin(self) -> None:
        cfg = self.backend.get_full_state(is_local=True, is_authenticated=True)["config"]
        self.assertEqual(cfg["remote_pin"], "4321")

    def test_state_reports_notify_enabled(self) -> None:
        cfg = self.backend.get_full_state(is_local=True, is_authenticated=True)["config"]
        self.assertIn("notify_any_enabled", cfg)
        self.assertFalse(cfg["notify_any_enabled"])


class ResolveFileTests(unittest.TestCase):
    def test_rejects_traversal_and_missing(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "bangumi"
            root.mkdir()
            (root / "a.mp4").write_bytes(b"x")
            (Path(d) / "secret.txt").write_text("s")
            self.assertIsNotNone(resolve_bangumi_file(root, "a.mp4"))
            self.assertIsNone(resolve_bangumi_file(root, "../secret.txt"))
            self.assertIsNone(resolve_bangumi_file(root, "nope.mp4"))
            self.assertIsNone(resolve_bangumi_file(root, ""))


class FilesOpenApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.backend = AniManagerBackend(Path(self.tmp.name))
        self.backend.config.web_port = 18765
        self.backend.env.bangumi_dir.mkdir(parents=True, exist_ok=True)
        (self.backend.env.bangumi_dir / "ep1.mp4").write_bytes(b"x")
        self.server = AniManagerWebServer(self.backend)
        _, self.port = self.server.start()
        self.handler_cls = self.server.httpd.RequestHandlerClass

    def tearDown(self) -> None:
        self.server.httpd.shutdown()
        self.server.httpd.server_close()
        self.tmp.cleanup()

    def _post(self, body: dict) -> tuple[int, dict]:
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/files/open",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_local_open_calls_player(self) -> None:
        with mock.patch.object(web_server, "open_local_file") as m:
            status, data = self._post({"rel_path": "ep1.mp4", "reveal": True})
        self.assertEqual(status, 200, data)
        m.assert_called_once()
        self.assertTrue(m.call_args.kwargs["reveal"])

    def test_missing_file_404(self) -> None:
        with mock.patch.object(web_server, "open_local_file") as m:
            status, _ = self._post({"rel_path": "../x.mp4"})
        self.assertEqual(status, 404)
        m.assert_not_called()

    def test_remote_cannot_open_host_files(self) -> None:
        self.backend.config.remote_auth_enabled = False
        with mock.patch.object(self.handler_cls, "_is_local", lambda self: False), \
             mock.patch.object(web_server, "open_local_file") as m:
            status, _ = self._post({"rel_path": "ep1.mp4"})
        self.assertEqual(status, 403)
        m.assert_not_called()


class FrontendContextTests(unittest.TestCase):
    """防止「已在本機的影片顯示下載到此裝置」這類情境錯置再發生。"""

    def setUp(self) -> None:
        self.html = (UI_DIR / "index.html").read_text(encoding="utf-8")
        self.js = (UI_DIR / "app.js").read_text(encoding="utf-8")
        self.css = (UI_DIR / "style.css").read_text(encoding="utf-8")

    def test_no_ambiguous_this_device_download(self) -> None:
        self.assertNotIn("下載到此裝置", self.html + self.js)

    def test_download_button_is_remote_only(self) -> None:
        self.assertIn('remote-only" style="text-decoration:none;">下載到這台裝置', self.js)
        self.assertIn('class="btn btn-primary btn-sm local-only" data-file-act="play"', self.js)

    def test_host_only_cookie_actions_hidden_remotely(self) -> None:
        self.assertIn('<div class="btn-group local-only">\n              <button id="btnCookieClipboard"', self.html)

    def test_context_css_rules_exist(self) -> None:
        self.assertIn("body:not(.ctx-local) .local-only", self.css)
        self.assertIn("body:not(.ctx-remote) .remote-only", self.css)

    def test_pin_not_rendered_in_stat_card(self) -> None:
        self.assertNotIn("PIN: ${d.config.remote_pin}", self.js)


if __name__ == "__main__":
    unittest.main()
