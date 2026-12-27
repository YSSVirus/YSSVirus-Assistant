"""certs.py: a missing Windows root certificate is fetched through Windows, then the request is tried once more.
No network: the TLS layer and Windows' chain builder are stood in for."""
import ssl
import sys
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import aictl  # noqa: E402  (installs certs.HTTPSHandler, like the real app)
import certs  # noqa: E402


def cert_error(msg="certificate verify failed: unable to get local issuer certificate"):
    e = ssl.SSLCertVerificationError(1, f"[SSL: CERTIFICATE_VERIFY_FAILED] {msg}")
    return urllib.error.URLError(e)


class Detect(unittest.TestCase):
    def test_cert_errors_are_told_apart(self):
        self.assertTrue(certs.is_cert_error(cert_error()))
        self.assertTrue(certs.is_cert_error(ssl.SSLCertVerificationError(1, "x")))
        self.assertFalse(certs.is_cert_error(urllib.error.URLError(ConnectionRefusedError())))
        self.assertFalse(certs.is_cert_error(urllib.error.URLError(ssl.SSLError(1, "WRONG_VERSION_NUMBER"))))

    def test_explanations_say_what_to_do(self):
        self.assertIn("date and time", certs.explain("h", certs.NOT_TIME_VALID, "X"))
        msg = certs.explain("h", certs.UNTRUSTED_ROOT, "Corp Filter CA")
        self.assertIn("Corp Filter CA", msg)
        self.assertIn("Wi-Fi sign-in", msg)
        self.assertIn("never skipped", msg)


class Handler(unittest.TestCase):
    def setUp(self):
        certs._tried.clear()
        self.h = certs.HTTPSHandler()
        self.req = urllib.request.Request("https://files.example.org/model.gguf")

    def test_installed_for_urlopen_and_new_openers(self):
        self.assertIs(urllib.request.HTTPSHandler, certs.HTTPSHandler)
        op = urllib.request.build_opener()
        self.assertTrue(any(isinstance(x, certs.HTTPSHandler) for x in op.handlers))

    def test_retries_with_fresh_roots_after_windows_fetched_one(self):
        calls = []

        def do_open(conn, req, **kw):
            calls.append(kw.get("context"))
            if len(calls) == 1:
                raise cert_error()
            return "response"

        with mock.patch.object(self.h, "do_open", side_effect=do_open), \
                mock.patch.object(certs, "repair", return_value=(True, "")) as rep:
            self.assertEqual(self.h.https_open(self.req), "response")
        rep.assert_called_once_with("files.example.org", 443)
        self.assertIsNot(calls[1], calls[0])  # a new context, which reads Windows' roots again
        self.assertTrue(calls[1].check_hostname)
        self.assertEqual(calls[1].verify_mode, ssl.CERT_REQUIRED)  # never weakened

    def test_says_why_when_windows_does_not_trust_it_either(self):
        with mock.patch.object(self.h, "do_open", side_effect=cert_error()), \
                mock.patch.object(certs, "repair", return_value=(False, "the reason")):
            with self.assertRaises(urllib.error.URLError) as cm:
                self.h.https_open(self.req)
        self.assertEqual(cm.exception.reason, "the reason")

    def test_hostname_mismatch_is_explained_without_probing(self):
        err = cert_error("certificate verify failed: Hostname mismatch, certificate is not valid for 'x'.")
        with mock.patch.object(self.h, "do_open", side_effect=err), mock.patch.object(certs, "repair") as rep:
            with self.assertRaises(urllib.error.URLError) as cm:
                self.h.https_open(self.req)
        rep.assert_not_called()
        self.assertIn("different site", cm.exception.reason)

    def test_other_errors_pass_through(self):
        err = urllib.error.URLError(ConnectionRefusedError())
        with mock.patch.object(self.h, "do_open", side_effect=err), mock.patch.object(certs, "repair") as rep:
            with self.assertRaises(urllib.error.URLError) as cm:
                self.h.https_open(self.req)
        rep.assert_not_called()
        self.assertIs(cm.exception, err)

    def test_each_site_is_probed_once(self):
        with mock.patch.object(certs, "_peer_chain", return_value=[b"leaf"]) as peer, \
                mock.patch.object(certs, "_windows_chain", return_value=(certs.UNTRUSTED_ROOT, "Filter")), \
                mock.patch.object(certs.sys, "platform", "win32"):
            a = certs.repair("bad.example.org")
            b = certs.repair("bad.example.org")
        self.assertEqual(a, b)
        self.assertFalse(a[0])
        self.assertEqual(peer.call_count, 1)


class OtherPc(unittest.TestCase):
    def test_https_to_the_plain_http_assistant_says_use_http(self):
        e = urllib.error.URLError(ssl.SSLError(1, "[SSL: WRONG_VERSION_NUMBER] wrong version number"))
        msg = str(aictl.unreachable("https://203.0.113.5:8080", e))
        self.assertIn("http://203.0.113.5:8080", msg)
        self.assertIn("doesn't speak https", msg)

    def test_unreachable_mentions_other_networks(self):
        msg = str(aictl.unreachable("http://203.0.113.5:8080", urllib.error.URLError(TimeoutError())))
        self.assertIn("another network", msg)


@unittest.skipUnless(sys.platform == "win32", "Windows' chain builder")
class WindowsChain(unittest.TestCase):
    def test_a_lone_self_signed_certificate_is_not_trusted(self):
        # A self-signed certificate made for this test (no network): Windows must answer "untrusted root".
        der = Path(__file__).with_name("selfsigned_test.der")
        if not der.exists():
            self.skipTest("no test certificate")
        status, issuer = certs._windows_chain([der.read_bytes()])
        self.assertTrue(status & certs.UNTRUSTED_ROOT)
        self.assertEqual(issuer, "YSS test only")


if __name__ == "__main__":
    unittest.main()
