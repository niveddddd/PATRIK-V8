import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import desktop_launcher as launcher


class DesktopLauncherTests(unittest.TestCase):
    def test_port_storage_handles_default_valid_and_invalid_config(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "config.json"
            self.assertEqual(launcher.configured_port(config), 8766)
            config.write_text('{"port": "9123"}', encoding="utf-8")
            self.assertEqual(launcher.configured_port(config), 9123)
            for invalid in ('{"port":0}', '{"port":true}', '{"port":65536}', '[]', 'oops'):
                with self.subTest(invalid=invalid):
                    config.write_text(invalid, encoding="utf-8")
                    with self.assertRaises(launcher.LaunchError):
                        launcher.configured_port(config)

    @patch("desktop_launcher.http.client.HTTPConnection")
    def test_health_requires_correct_build_and_probes_loopback_only(self, factory):
        conn = factory.return_value
        conn.getresponse.return_value.status = 200
        identity = {"ok": True, "app": launcher.APP_NAME, "desktop_build": launcher.DESKTOP_BUILD}
        conn.getresponse.return_value.read.return_value = json.dumps(identity).encode()
        self.assertTrue(launcher.check_health(9123))
        factory.assert_called_once_with("127.0.0.1", 9123, timeout=1.2)
        conn.close.assert_called_once()
        identity.pop("desktop_build")
        conn.getresponse.return_value.read.return_value = json.dumps(identity).encode()
        with self.assertRaisesRegex(launcher.LaunchError, "different PATRIK version"):
            launcher.check_health(9123)
        conn.getresponse.return_value.status = 302
        with self.assertRaisesRegex(launcher.LaunchError, "different service"):
            launcher.check_health(9123)

    @patch("desktop_launcher.http.client.HTTPConnection")
    def test_only_refused_connection_is_a_free_port(self, factory):
        conn = factory.return_value
        conn.request.side_effect = ConnectionRefusedError
        self.assertFalse(launcher.check_health(9123))
        conn.request.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            launcher.check_health(9123)

    @patch("desktop_launcher.subprocess.Popen")
    @patch("desktop_launcher.check_health", return_value=True)
    @patch("desktop_launcher.find_edge", return_value=Path("msedge.exe"))
    def test_running_app_launches_edge_on_passkey_compatible_origin(self, edge, health, popen):
        with tempfile.TemporaryDirectory() as directory:
            launcher.open_desktop_window(Path(directory))
        health.assert_called_once_with(8766)
        popen.assert_called_once_with(
            ["msedge.exe", "--app=http://localhost:8766/"],
            cwd=launcher.ROOT,
        )
