"""Which TLS certificates the agents accept from a server."""

import importlib.util
import ssl

import pytest

from conftest import ROOT

CERTS = ROOT / "tests" / "certs"
HOST = "server.home.arpa"


@pytest.fixture(params=["windows", "linux"])
def context_for(request, monkeypatch):
    """ssl_context() from each agent's own copy of gsa_server.py, on a system
    that trusts the given certificate file."""
    def build(trusted):
        monkeypatch.setenv("SSL_CERT_FILE", str(CERTS / trusted))
        spec = importlib.util.spec_from_file_location(
            "gsa_server_copy", ROOT / request.param / "gsa_server.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        # Not this computer's own certificates.
        module._CA_BUNDLES = ()
        return module.ssl_context()
    return build


def connect(context, certificate="server.pem", host=HOST):
    """A TLS handshake in memory with a server that has this certificate."""
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.load_cert_chain(CERTS / certificate)
    to_server, to_client = ssl.MemoryBIO(), ssl.MemoryBIO()
    client = context.wrap_bio(to_client, to_server, server_hostname=host)
    server = server_context.wrap_bio(to_server, to_client, server_side=True)
    for _ in range(5):
        for side in client, server:
            try:
                side.do_handshake()
            except ssl.SSLWantReadError:
                pass
    return client.getpeercert()


def test_a_homemade_certificate_authority_works(context_for):
    assert connect(context_for("homemade-ca.pem"))


def test_an_unknown_certificate_authority_is_refused(context_for):
    # Trusts only an unrelated certificate.
    with pytest.raises(ssl.SSLCertVerificationError, match="local issuer|self.signed"):
        connect(context_for("expired.pem"))


def test_another_servers_certificate_is_refused(context_for):
    with pytest.raises(ssl.SSLCertVerificationError, match="Hostname mismatch"):
        connect(context_for("homemade-ca.pem"), host="other.home.arpa")


def test_an_expired_certificate_is_refused(context_for):
    with pytest.raises(ssl.SSLCertVerificationError, match="expired"):
        connect(context_for("homemade-ca.pem"), certificate="expired.pem")
