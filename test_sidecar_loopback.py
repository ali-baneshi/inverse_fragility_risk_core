"""Loopback-only development mode must bind the intended socket family."""

import contextlib
import http.client
import io
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import sidecar


class SidecarLoopbackTests(unittest.TestCase):
    def test_non_ascii_bearer_is_rejected_without_terminating_handler(self):
        for token in ("é", " padded", "padded "):
            with self.subTest(token=token), self.assertRaises(ValueError):
                sidecar.AuthConfig(operator_token=token, trader_token="trader")
        auth = sidecar.AuthConfig(operator_token="operator", trader_token="trader")
        self.assertIsNone(auth.role_for_token("é"))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with sidecar.SidecarEngine(root / "state.json", root / "audit.jsonl") as engine:
                server = sidecar.BoundedThreadingHTTPServer(
                    ("127.0.0.1", 0), sidecar.make_handler(engine, auth)
                )
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=2.0)
                try:
                    connection.request("GET", "/health", headers={"Authorization": "Bearer é"})
                    response = connection.getresponse()
                    self.assertEqual(response.status, 401)
                    response.read()
                    connection.request("GET", "/health", headers={"Authorization": "Bearer trader"})
                    response = connection.getresponse()
                    self.assertEqual(response.status, 200)
                    response.read()
                finally:
                    connection.close()
                    server.shutdown()
                    server.server_close()
                    thread.join(timeout=2.0)
                self.assertFalse(thread.is_alive())

    def test_localhost_is_bound_to_numeric_ipv4_without_dns(self):
        seen = []
        original_bind = socket.socket.bind

        def record_bind(sock, address):
            seen.append(address)
            return original_bind(sock, address)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            argv = ["sidecar.py", "--host", "localhost", "--port", "0",
                    "--state", str(root / "state.json"), "--audit", str(root / "audit.jsonl"),
                    "--allow-insecure-local-dev"]
            with patch.object(sys, "argv", argv), patch.object(socket.socket, "bind", record_bind), \
                 patch.object(sidecar.BoundedThreadingHTTPServer, "serve_forever"), \
                 contextlib.redirect_stdout(io.StringIO()):
                sidecar.main()
        self.assertEqual(seen, [("127.0.0.1", 0)])

    def test_ipv6_loopback_serves_health_and_main_selects_ipv6(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            argv = ["sidecar.py", "--host", "::1", "--port", "0",
                    "--state", str(root / "state.json"), "--audit", str(root / "audit.jsonl"),
                    "--allow-insecure-local-dev"]
            with patch.object(sys, "argv", argv), \
                 patch.object(sidecar.BoundedThreadingHTTPServerV6, "serve_forever", autospec=True) as serve, \
                 contextlib.redirect_stdout(io.StringIO()) as output:
                sidecar.main()
            self.assertIsInstance(serve.call_args.args[0], sidecar.BoundedThreadingHTTPServerV6)
            self.assertIn("http://[::1]:0", output.getvalue())
            with sidecar.SidecarEngine(root / "state.json", root / "audit.jsonl") as engine:
                server = sidecar.BoundedThreadingHTTPServerV6(
                    ("::1", 0), sidecar.make_handler(engine, sidecar.AuthConfig(enabled=False))
                )
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                connection = http.client.HTTPConnection("::1", server.server_address[1], timeout=2.0)
                try:
                    connection.request("GET", "/health")
                    response = connection.getresponse()
                    self.assertEqual(response.status, 200)
                    self.assertIn(b'"risk_gate_ready": false', response.read())
                finally:
                    connection.close()
                    server.shutdown()
                    server.server_close()
                    thread.join(timeout=2.0)
                self.assertFalse(thread.is_alive())


if __name__ == "__main__":
    unittest.main()
