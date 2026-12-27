"""HTTPS certificates on Windows: let Windows fetch a missing root certificate, then try again.

Python on Windows only trusts the root certificates Windows has already downloaded. Windows fetches the
others on demand ("automatic root update"), but only when one of its own programs (Edge, PowerShell)
builds a chain, never for Python. A fresh PC has few roots yet, so downloads from GitHub or Hugging
Face's file servers can fail with CERTIFICATE_VERIFY_FAILED while the same address opens fine in Edge.

`install()` makes every urllib HTTPS request in this process do what Edge does when that happens: it
reads the certificates the site sent (without trusting them), asks Windows' own chain builder about
them (which downloads the root if Microsoft's root program trusts it), and tries once more with the
normal checks. Nothing is ever trusted that Windows doesn't trust, and the check is never skipped.

When Windows doesn't trust the site either, the error says why in plain words: the PC's clock is off,
or something on the network (a Wi-Fi sign-in page, a school/work filter, antivirus HTTPS scanning) is
replacing secure connections.

Standard library only (ctypes for crypt32 on Windows).
"""
from __future__ import annotations

import ctypes
import http.client
import socket
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

_lock = threading.Lock()
_tried: dict[str, tuple[bool, str]] = {}  # host:port -> (fixed, why), so a bad site isn't probed on every request
_installed = False

# CERT_TRUST_STATUS.dwErrorStatus bits
NOT_TIME_VALID = 0x1
REVOKED = 0x4
UNTRUSTED_ROOT = 0x20
PARTIAL_CHAIN = 0x10000


def is_cert_error(e: BaseException) -> bool:
    """Did this fail because the certificate couldn't be verified (not a refused connection, a 404 ...)?"""
    seen = set()
    while e is not None and id(e) not in seen:
        seen.add(id(e))
        if isinstance(e, ssl.SSLCertVerificationError):
            return True
        if "CERTIFICATE_VERIFY_FAILED" in str(e):
            return True
        e = getattr(e, "reason", None) if isinstance(e, urllib.error.URLError) else (e.__cause__ or e.__context__)
    return False


def _peer_chain(host: str, port: int, timeout: float) -> list[bytes]:
    """The certificates the site sends, leaf first (DER). Read only to show them to Windows, never trusted."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with socket.create_connection((host, port), timeout=timeout) as raw, \
            ctx.wrap_socket(raw, server_hostname=host) as s:
        get = getattr(s, "get_unverified_chain", None)  # Python 3.13+
        chain = [c if isinstance(c, bytes) else c.public_bytes(ssl.ENCODING_DER) for c in (get() or [])] if get else []
        return chain or [s.getpeercert(binary_form=True)]


def _windows_chain(chain: list[bytes]) -> tuple[int, str]:
    """Ask Windows to build a trust chain for these certificates (it may download the root while doing so).
    Returns (error bits, issuer of the site's certificate); 0 means Windows trusts it now."""
    from ctypes import wintypes as wt
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    ENC = 0x1 | 0x10000  # X509_ASN_ENCODING | PKCS_7_ASN_ENCODING

    class USAGE(ctypes.Structure):
        _fields_ = [("dwType", wt.DWORD), ("cUsageIdentifier", wt.DWORD), ("rgpszUsageIdentifier", ctypes.c_void_p)]

    class PARA(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("RequestedUsage", USAGE)]

    class TRUST(ctypes.Structure):
        _fields_ = [("dwErrorStatus", wt.DWORD), ("dwInfoStatus", wt.DWORD)]

    class CHAIN(ctypes.Structure):  # only the first fields of CERT_CHAIN_CONTEXT are read
        _fields_ = [("cbSize", wt.DWORD), ("TrustStatus", TRUST)]

    crypt32.CertOpenStore.restype = ctypes.c_void_p
    crypt32.CertOpenStore.argtypes = [ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p]
    crypt32.CertAddEncodedCertificateToStore.argtypes = [ctypes.c_void_p, wt.DWORD, ctypes.c_char_p, wt.DWORD,
                                                        wt.DWORD, ctypes.POINTER(ctypes.c_void_p)]
    crypt32.CertGetCertificateChain.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                               ctypes.POINTER(PARA), wt.DWORD, ctypes.c_void_p,
                                               ctypes.POINTER(ctypes.POINTER(CHAIN))]
    crypt32.CertFreeCertificateChain.argtypes = [ctypes.POINTER(CHAIN)]
    crypt32.CertFreeCertificateContext.argtypes = [ctypes.c_void_p]
    crypt32.CertCloseStore.argtypes = [ctypes.c_void_p, wt.DWORD]
    crypt32.CertGetNameStringW.argtypes = [ctypes.c_void_p, wt.DWORD, wt.DWORD, ctypes.c_void_p,
                                          ctypes.c_wchar_p, wt.DWORD]

    store = crypt32.CertOpenStore(2, 0, None, 0, None)  # CERT_STORE_PROV_MEMORY: these certificates only
    if not store:
        raise OSError("CertOpenStore failed")
    leaf = ctypes.c_void_p()
    chain_ctx = ctypes.POINTER(CHAIN)()
    try:
        for i, der in enumerate(chain):
            out = ctypes.byref(leaf) if i == 0 else None
            if not crypt32.CertAddEncodedCertificateToStore(store, ENC, der, len(der), 4, out):  # ADD_ALWAYS
                if i == 0:
                    raise OSError("Windows couldn't read the site's certificate")
        para = PARA(ctypes.sizeof(PARA), USAGE(0, 0, None))
        if not crypt32.CertGetCertificateChain(None, leaf, None, store, ctypes.byref(para), 0, None,
                                               ctypes.byref(chain_ctx)):
            raise OSError(f"CertGetCertificateChain failed ({ctypes.get_last_error()})")
        status = chain_ctx.contents.TrustStatus.dwErrorStatus
        buf = ctypes.create_unicode_buffer(256)
        crypt32.CertGetNameStringW(leaf, 4, 1, None, buf, 256)  # SIMPLE_DISPLAY, ISSUER_FLAG
        return status, buf.value
    finally:
        if chain_ctx:
            crypt32.CertFreeCertificateChain(chain_ctx)
        if leaf:
            crypt32.CertFreeCertificateContext(leaf)
        crypt32.CertCloseStore(store, 0)


def explain(host: str, status: int, issuer: str) -> str:
    """Why Windows doesn't trust it either, in words a person can act on."""
    if status & NOT_TIME_VALID:
        return (f"{host}'s security certificate isn't valid at this PC's date and time "
                f"({time.strftime('%Y-%m-%d %H:%M')}). Check the clock in Windows Settings → Time & language "
                "(turn on 'Set time automatically'), then try again.")
    if status & REVOKED:
        return f"{host}'s security certificate has been withdrawn (revoked), so the connection was refused."
    return (f"{host} answered with a security certificate from '{issuer or 'an unknown issuer'}', which Windows "
            "doesn't trust either. Something between this PC and the internet is replacing secure connections: "
            "a Wi-Fi sign-in page (open any website in a browser and sign in), a school or work network filter, "
            "or antivirus 'HTTPS scanning'. Sign in to the Wi-Fi, turn that scanning off, or use another "
            "connection, then try again. (The check is never skipped.)")


def repair(host: str, port: int = 443, timeout: float = 15) -> tuple[bool, str]:
    """Let Windows fetch a missing root for `host`. Returns (now trusted, why not). Tried once per host."""
    key = f"{host}:{port}"
    with _lock:
        if key in _tried:
            return _tried[key]
    if sys.platform != "win32":
        res = (False, f"{host}'s security certificate couldn't be checked: this PC doesn't have the certificate "
                      "authority it was issued by (update the system's CA certificates).")
    else:
        try:
            status, issuer = _windows_chain(_peer_chain(host, port, timeout))
            res = (True, "") if status == 0 else (False, explain(host, status, issuer))
        except (OSError, ValueError, ssl.SSLError) as e:
            res = (False, f"{host}'s security certificate couldn't be checked ({e}). Opening https://{host} once "
                          "in Edge usually fixes this on Windows.")
    with _lock:
        _tried[key] = res
    return res


class HTTPSHandler(urllib.request.HTTPSHandler):
    """urllib's HTTPS handler, plus: on a certificate error, let Windows fetch the root and try once more.
    Used for every hop of a redirect too (each hop comes through https_open)."""

    def __init__(self, debuglevel=None, context=None, check_hostname=None):
        self._own_context = context is None  # only a default context is refreshed after a fix
        super().__init__(debuglevel, context, check_hostname)

    @staticmethod
    def fresh_context() -> ssl.SSLContext:
        """A new default context: it reads Windows' root certificates again, including any just fetched.
        (urllib makes its context once per handler, so the old one never sees a new root.)"""
        ctx = ssl.create_default_context()
        ctx.set_alpn_protocols(["http/1.1"])
        ctx.post_handshake_auth = True
        return ctx

    def https_open(self, req):
        try:
            return super().https_open(req)
        except urllib.error.URLError as e:
            if not is_cert_error(e):
                raise
            u = urllib.parse.urlsplit(req.full_url)  # this hop's address (not a proxy's)
            if not u.hostname:
                raise
            if "Hostname mismatch" in str(getattr(e, "reason", e)):  # a missing root can't cause this
                raise urllib.error.URLError(
                    f"{u.hostname} answered with a security certificate made for a different site. That usually "
                    "means a Wi-Fi sign-in page or a network filter is answering instead of the real site: open "
                    "any website in a browser and sign in to the Wi-Fi, or use another connection, then try "
                    "again. (The check is never skipped.)") from e
            fixed, why = repair(u.hostname, u.port or 443)
            if not fixed:
                raise urllib.error.URLError(why) from e
            if not self._own_context:
                return super().https_open(req)
            self._context = self.fresh_context()  # later requests through this handler see the new root too
            return self.do_open(http.client.HTTPSConnection, req, context=self._context)


def install() -> None:
    """Use HTTPSHandler for urlopen and for every opener built afterwards (build_opener looks the default
    handler classes up by name when it's called). Safe to call more than once."""
    global _installed
    with _lock:
        if _installed:
            return
        _installed = True
    urllib.request.HTTPSHandler = HTTPSHandler
    urllib.request.install_opener(urllib.request.build_opener())
