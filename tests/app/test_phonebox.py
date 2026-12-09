"""
Panel PhoneBox (services/app/phonebox.py y routes/app/phonebox.py): qué se
manda, a quién, y quién puede encender o parar sin sesión.
"""
import hashlib
import http.server
import json
import shutil
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from fastapi import HTTPException

from routes.app import phonebox as phonebox_routes
from services.app import phonebox

KEY = "clave-de-prueba-0123456789abcdef"


def fake_request(host="192.168.1.36", key=KEY, headers=None):
    all_headers = {"x-phonebox-key": key} if key is not None else {}
    all_headers.update(headers or {})
    return SimpleNamespace(headers=all_headers, client=SimpleNamespace(host=host))


def settings(**overrides):
    base = {"url": "https://192.168.1.36:8766", "fingerprint": "a" * 64, "token": "tok", "action_key": KEY}
    base.update(overrides)
    return base


class LocalNetworkTests(unittest.TestCase):
    def test_local_addresses(self):
        for host in ["192.168.1.36", "10.0.0.5", "172.16.3.4", "127.0.0.1", "::1", "100.101.102.103",
                     "::ffff:192.168.1.36", "fd7a:115c:a1e0::1"]:
            with self.subTest(host=host):
                self.assertTrue(phonebox_routes.from_local_network(fake_request(host)))

    def test_public_and_odd_addresses(self):
        for host in ["8.8.8.8", "2001:4860::8888", "169.254.1.1", "0.0.0.0", "", "no-es-una-ip"]:
            with self.subTest(host=host):
                self.assertFalse(phonebox_routes.from_local_network(fake_request(host)))

    def test_through_a_proxy_never(self):
        # cloudflared llega desde 127.0.0.1 pero con sus cabeceras.
        for header in ["cf-connecting-ip", "cf-ray", "x-forwarded-for", "x-real-ip", "forwarded"]:
            with self.subTest(header=header):
                request = fake_request("127.0.0.1", headers={header: "1.2.3.4"})
                self.assertFalse(phonebox_routes.from_local_network(request))


class CheckRequestTests(unittest.TestCase):
    def setUp(self):
        phonebox_routes._last_action = 0.0
        patcher = mock.patch.object(phonebox, "load_settings", return_value=settings())
        self.load = patcher.start()
        self.addCleanup(patcher.stop)

    def status(self, request):
        with self.assertRaises(HTTPException) as ctx:
            phonebox_routes.check_request(request)
        return ctx.exception.status_code

    def test_off_without_key_in_env(self):
        self.load.return_value = settings(action_key="")
        self.assertEqual(self.status(fake_request()), 404)

    def test_wrong_or_missing_key(self):
        self.assertEqual(self.status(fake_request(key="otra")), 403)
        self.assertEqual(self.status(fake_request(key=None)), 403)
        self.assertEqual(self.status(fake_request(key="")), 403)

    def test_right_key_from_outside_is_refused(self):
        self.assertEqual(self.status(fake_request("8.8.8.8")), 403)
        self.assertEqual(self.status(fake_request("127.0.0.1", headers={"cf-connecting-ip": "8.8.8.8"})), 403)

    def test_right_key_and_rate_limit(self):
        phonebox_routes.check_request(fake_request())
        self.assertEqual(self.status(fake_request()), 429)
        phonebox_routes._last_action -= phonebox_routes.MIN_SECONDS_BETWEEN_ACTIONS
        phonebox_routes.check_request(fake_request())


class StartTests(unittest.TestCase):
    def setUp(self):
        phonebox_routes._last_action = 0.0
        self.patches = [
            mock.patch.object(phonebox, "load_settings", return_value=settings()),
            mock.patch.object(phonebox_routes, "get_modpacks", return_value=["atm10", "vanilla"]),
            mock.patch.object(phonebox_routes.activity, "record"),
            mock.patch.object(phonebox, "set_message"),
        ]
        self.mocks = [p.start() for p in self.patches]
        for p in self.patches:
            self.addCleanup(p.stop)

    def test_starts_by_position_in_the_list(self):
        with mock.patch.object(phonebox_routes.server_control, "start_server") as start:
            response = phonebox_routes.phonebox_start(fake_request(), index=1)
        start.assert_called_once_with("vanilla")
        self.assertEqual(json.loads(response.body), {"success": True, "modpack": "vanilla"})
        self.mocks[2].assert_called_once()
        self.assertEqual(self.mocks[2].call_args.args[:2], ("server.start", "PhoneBox"))

    def test_out_of_range(self):
        with mock.patch.object(phonebox_routes.server_control, "start_server") as start:
            for index in (-1, 2, 99):
                phonebox_routes._last_action = 0.0
                with self.subTest(index=index), self.assertRaises(HTTPException) as ctx:
                    phonebox_routes.phonebox_start(fake_request(), index=index)
                self.assertEqual(ctx.exception.status_code, 404)
        start.assert_not_called()

    def test_eula_is_never_accepted_from_here(self):
        with mock.patch.object(phonebox_routes.server_control, "start_server",
                               side_effect=phonebox_routes.server_control.EulaRequiredError()):
            response = phonebox_routes.phonebox_start(fake_request(), index=0)
        self.assertEqual(response.status_code, 409)
        self.mocks[2].assert_not_called()


class SnapshotTests(unittest.TestCase):
    def test_clean_line(self):
        self.assertEqual(phonebox.clean_line("\x1b[33m[Deployer] hola\x1b[0m\r"), "[Deployer] hola")
        self.assertEqual(len(phonebox.clean_line("x" * 1000)), phonebox.MAX_LINE_CHARS)

    def test_stopped_server(self):
        with mock.patch.object(phonebox.proc_module, "mc_process", None), \
             mock.patch.object(phonebox, "get_modpacks", return_value=["a", "b"]):
            data = phonebox.snapshot()
        self.assertEqual(data["state"], "stopped")
        self.assertEqual(data["players"], [])
        self.assertEqual(data["servers"], ["a", "b"])
        self.assertIsNone(data["modpack"])
        # Lo que viaja no puede llevar rutas del disco.
        self.assertNotIn("/", json.dumps({k: v for k, v in data.items() if k != "console"}))

    def test_push_target(self):
        self.assertEqual(phonebox.push_target(settings()), ("192.168.1.36", 8766))
        for bad in [settings(url="http://192.168.1.36:8766"), settings(token=""), settings(fingerprint="abc"),
                    settings(url="https://"), settings(url="https://x:99999")]:
            with self.subTest(bad=bad):
                self.assertIsNone(phonebox.push_target(bad))


@unittest.skipIf(shutil.which("openssl") is None, "hace falta openssl para el certificado de prueba")
class PusherTests(unittest.TestCase):
    """Un PhoneBox falso con certificado autofirmado: con la huella buena recibe el estado, con otra nada."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cert, keyfile = Path(cls.tmp.name) / "cert.pem", Path(cls.tmp.name) / "key.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=pb",
                        "-keyout", str(keyfile), "-out", str(cert)], check=True, capture_output=True)
        cls.received = []

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                cls.received.append((self.path, self.headers.get("Authorization"), body))
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *args):
                pass

        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        # El cliente corta la conexión a propósito con la huella mala: no es un error del servidor falso.
        cls.server.handle_error = lambda request, address: None
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, keyfile)
        cls.server.socket = context.wrap_socket(cls.server.socket, server_side=True)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        der = ssl.PEM_cert_to_DER_cert(cert.read_text())
        cls.fingerprint = hashlib.sha256(der).hexdigest()
        cls.url = f"https://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.tmp.cleanup()

    def setUp(self):
        self.received.clear()

    def test_right_fingerprint(self):
        pusher = phonebox.Pusher()
        pusher.push(settings(url=self.url, fingerprint=self.fingerprint), {"state": "stopped"})
        pusher.push(settings(url=self.url, fingerprint=self.fingerprint), {"state": "running"})
        pusher.close()
        self.assertEqual(len(self.received), 2)
        path, auth, body = self.received[1]
        self.assertEqual(path, f"/api/push/mc?ttl={phonebox.TTL_SECONDS}")
        self.assertEqual(auth, "Bearer tok")
        self.assertEqual(json.loads(body), {"state": "running"})

    def test_wrong_fingerprint_sends_nothing(self):
        pusher = phonebox.Pusher()
        with self.assertRaises(phonebox.FingerprintMismatch):
            pusher.push(settings(url=self.url, fingerprint="b" * 64), {"state": "stopped"})
        time.sleep(0.1)
        self.assertEqual(self.received, [])


if __name__ == "__main__":
    unittest.main()
