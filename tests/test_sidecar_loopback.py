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

from inverse_fragility import sidecar


class SidecarLoopbackTests(unittest.TestCase):
    def test_authenticated_malformed_capital_bodies_halt_across_restart(self):
        for body in (b"{", b"[]"):
            with self.subTest(body=body), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                state, audit = root / "state.json", root / "audit.jsonl"
                with sidecar.SidecarEngine(state, audit) as engine:
                    auth = sidecar.AuthConfig(operator_token="operator", trader_token="trader")
                    server = sidecar.BoundedThreadingHTTPServer(
                        ("127.0.0.1", 0), sidecar.make_handler(engine, auth)
                    )
                    thread = threading.Thread(target=server.serve_forever, daemon=True)
                    thread.start()
                    connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=2.0)
                    try:
                        connection.request("POST", "/capital_flow", body=body,
                                           headers={"Authorization": "Bearer operator"})
                        response = connection.getresponse()
                        self.assertEqual(response.status, 400)
                        response.read()
                    finally:
                        connection.close()
                        server.shutdown()
                        server.server_close()
                        thread.join(timeout=2.0)
                    self.assertFalse(thread.is_alive())
                    self.assertTrue(engine.core.fault_halted)
                with sidecar.SidecarEngine(state, audit) as reopened:
                    self.assertTrue(reopened.core.fault_halted)

    def test_accounting_framing_is_audited_after_authentication(self):
        cases = (
            ("/fill", "trader", (("Content-Length", "invalid"),), 400, True),
            ("/snapshot", "trader", (("Content-Length", str(sidecar.MAX_BODY_BYTES + 1)),), 413, True),
            ("/fill", "trader", (("Content-Length", "0"), ("Content-Length", "0")), 400, True),
            ("/fill", "trader", (("Transfer-Encoding", "chunked"),), 400, True),
            ("/fill", "wrong", (("Content-Length", "invalid"),), 401, False),
            ("/fill", "operator", (("Content-Length", "invalid"),), 403, False),
            ("/capital_flow", "operator", (("Content-Length", "invalid"),), 400, True),
            ("/capital_flow", "wrong", (("Content-Length", "invalid"),), 401, False),
            ("/capital_flow", "trader", (("Content-Length", "invalid"),), 403, False),
        )
        for path, token, headers, expected, halted in cases:
            with self.subTest(path=path, token=token, headers=headers), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                state, audit = root / "state.json", root / "audit.jsonl"
                with sidecar.SidecarEngine(state, audit) as engine:
                    auth = sidecar.AuthConfig(operator_token="operator", trader_token="trader")
                    server = sidecar.BoundedThreadingHTTPServer(("127.0.0.1", 0), sidecar.make_handler(engine, auth))
                    thread = threading.Thread(target=server.serve_forever, daemon=True)
                    thread.start()
                    connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=2.0)
                    try:
                        connection.putrequest("POST", path)
                        connection.putheader("Authorization", f"Bearer {token}")
                        for name, value in headers:
                            connection.putheader(name, value)
                        connection.endheaders()
                        response = connection.getresponse()
                        self.assertEqual(response.status, expected)
                        response.read()
                    finally:
                        connection.close()
                        server.shutdown()
                        server.server_close()
                        thread.join(timeout=2.0)
                    self.assertFalse(thread.is_alive())
                    self.assertEqual(engine.core.fault_halted, halted)
                    if expected in (400, 413):
                        self.assertIn(path.strip("/") + "_rejected", audit.read_text())
                if halted:
                    with sidecar.SidecarEngine(state, audit) as reopened:
                        self.assertTrue(reopened.core.fault_halted)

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
            argv = ["inverse_fragility.sidecar.py", "--host", "localhost", "--port", "0",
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
            argv = ["inverse_fragility.sidecar.py", "--host", "::1", "--port", "0",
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
