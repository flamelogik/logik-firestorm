"""Remote access: the bridge's second listener (TLS, allow_from, its own token, Host
check, the Read-only rule), with a stand-in Flame and 127.0.0.1 as the remote machine."""

import http.client
import os
import socket
import ssl
import stat
import time

import pytest

from conftest import (REMOTE_NAME, call, free_port, https_call, remote_config, remote_settings,
                      tls_context)


def test_no_remote_config_means_no_second_listener(remote, capsys):
    fb = remote[0]
    for entry in (None, {}, remote_settings(free_port(), enabled=False)):
        with remote_config(fb, entry):
            capsys.readouterr()
            fb._start_remote()
            assert fb._remote_server is None
            assert "Remote access" not in capsys.readouterr().out


def test_empty_allow_from_or_a_bad_setting_refuses_remote_but_local_works(remote, bridge, capsys):
    fb, rport, _, _ = remote
    _, port, token = bridge
    with remote_config(fb, remote_settings(free_port(), allow_from=[])):
        assert fb._remote_server is None
        assert "remote.allow_from" in capsys.readouterr().out
        assert call(port, "/status")[0] == 200
        assert call(port, "/execute", {"action": "get_version"}, token=token)[0] == 200
    with remote_config(fb, remote_settings(free_port(), allow_from=["10.0.0.0/99"])):
        assert fb._remote_server is None
        assert "Remote access not started" in capsys.readouterr().out
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        with remote_config(fb, remote_settings(taken.getsockname()[1])):
            assert fb._remote_server is None
            assert "Remote access not started" in capsys.readouterr().out
            assert call(port, "/status")[0] == 200


def test_remote_listener_speaks_tls_only(remote):
    _, rport, token, cert = remote
    conn = http.client.HTTPConnection("127.0.0.1", rport, timeout=5)
    with pytest.raises((OSError, http.client.HTTPException)):
        conn.request("GET", "/status", headers={"Host": f"{REMOTE_NAME}:{rport}"})
        conn.getresponse()
    conn.close()
    assert https_call(rport, cert, "/status")[0] == 200


def test_remote_files_are_private(remote):
    fb, _, _, cert = remote
    assert stat.S_IMODE(os.stat(fb.REMOTE_TOKEN_PATH).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(os.path.join(fb.TLS_DIR, "key.pem")).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(fb.TLS_DIR).st_mode) == 0o700


def test_client_outside_allow_from_is_refused(remote):
    fb, _, token, cert = remote
    port = free_port()
    with remote_config(fb, remote_settings(port, allow_from=["192.0.2.0/24"])):
        assert fb._remote_server is not None
        with pytest.raises(OSError):
            https_call(port, cert, "/status", token=token)


def test_allow_from_takes_machine_names_as_well_as_addresses(remote, capsys):
    fb, _, token, cert = remote
    port = free_port()
    with remote_config(fb, remote_settings(port, allow_from=["localhost"])):
        assert fb._remote_server is not None
        assert "localhost (" in capsys.readouterr().out          # the console shows what it resolved to
        assert https_call(port, cert, "/status")[0] == 200
    # A name that can't be looked up is left out (allowing less), the rest still applies
    port = free_port()
    with remote_config(fb, remote_settings(port, allow_from=["no-such-host.invalid", "192.0.2.0/24"])):
        assert fb._remote_server is not None
        assert "could not be looked up" in capsys.readouterr().out
        with pytest.raises(OSError):
            https_call(port, cert, "/status", token=token)
    # Only names that can't be looked up: nobody would be allowed, so it doesn't start
    with remote_config(fb, remote_settings(free_port(), allow_from=["no-such-host.invalid"])):
        assert fb._remote_server is None
        assert "Remote access not started" in capsys.readouterr().out


def test_remote_refuses_cross_origin_requests(remote):
    _, rport, rtoken, cert = remote
    status, _, hdrs = https_call(rport, cert, "/execute", {"action": "get_version"}, token=rtoken,
                                 method="OPTIONS")
    assert status == 403
    assert "Access-Control-Allow-Origin" not in hdrs
    status, _, hdrs = https_call(rport, cert, "/execute", {"action": "get_version"}, token=rtoken)
    assert status == 200 and "Access-Control-Allow-Origin" not in hdrs
    # A page elsewhere can't add the token (that needs a preflight), and no cookie carries it
    status, _, hdrs = https_call(rport, cert, "/execute", {"action": "run_python",
                                                          "params": {"code": "result = 1"}})
    assert status == 401 and "Access-Control-Allow-Origin" not in hdrs


def test_each_listener_accepts_only_its_own_token(remote, bridge):
    _, rport, rtoken, cert = remote
    _, port, token = bridge
    assert rtoken != token
    assert https_call(rport, cert, "/execute", {"action": "get_version"}, token=token)[0] == 401
    assert https_call(rport, cert, "/execute", {"action": "get_version"})[0] == 401
    status, body, _ = https_call(rport, cert, "/execute", {"action": "get_version"}, token=rtoken)
    assert status == 200 and body["result"] == {"version": "stand-in"}
    assert call(port, "/execute", {"action": "get_version"}, token=rtoken)[0] == 401


def test_remote_answers_only_to_its_own_names(remote):
    _, rport, rtoken, cert = remote
    assert https_call(rport, cert, "/status", host="evil.example")[0] == 403
    assert https_call(rport, cert, "/execute", {"action": "get_version"}, token=rtoken,
                      host="evil.example")[0] == 403
    assert https_call(rport, cert, "/status", host="127.0.0.1")[0] == 403    # not one of its addresses
    assert https_call(rport, cert, "/status", host=REMOTE_NAME)[0] == 200    # remote.hostnames
    assert https_call(rport, cert, "/status", host=socket.gethostname().lower())[0] == 200
    conn = http.client.HTTPSConnection("127.0.0.1", rport, context=ssl._create_unverified_context(), timeout=5)
    conn.request("GET", "/status", headers={"Host": f"{REMOTE_NAME}:1234"})  # wrong port
    assert conn.getresponse().status == 403
    conn.close()


def test_remote_read_only_can_go_on_but_off_only_when_the_site_allows(remote, bridge):
    fb, rport, rtoken, cert = remote
    _, port, token = bridge
    try:
        status, body, _ = https_call(rport, cert, "/read_only", {"enabled": True}, token=rtoken)
        assert status == 200 and body["read_only"] is True
        status, body, _ = https_call(rport, cert, "/read_only", {"enabled": False}, token=rtoken)
        assert status == 403 and "workstation" in body["error"]
        assert fb.read_only() is True
        # the local listener is unchanged
        assert call(port, "/read_only", {"enabled": False}, token=token)[0] == 200
        assert fb.read_only() is False
        with remote_config(fb, remote_settings(rport, allow_read_only_off=True)):
            fb.set_read_only(True)
            status, body, _ = https_call(rport, cert, "/read_only", {"enabled": False}, token=rtoken)
            assert status == 200 and body["read_only"] is False
    finally:
        fb.set_read_only(False)


def test_dashboard_works_over_remote_and_the_log_names_the_client(remote):
    _, rport, rtoken, cert = remote
    status, page, hdrs = https_call(rport, cert, "/")
    assert status == 200 and b"<html" in page.lower() and hdrs["Content-Type"].startswith("text/html")
    status, js, _ = https_call(rport, cert, "/static/dashboard.js")
    assert status == 200 and b"bridgeToken" in js
    assert https_call(rport, cert, "/execute", {"action": "get_version"}, token=rtoken)[0] == 200
    status, body, _ = https_call(rport, cert, "/log", token=rtoken)
    assert status == 200 and body["log"][-1]["action"] == "get_version"
    assert body["log"][-1]["client"] == "127.0.0.1"


def test_stalled_tls_handshake_does_not_block_others(remote, monkeypatch):
    fb, rport, rtoken, cert = remote
    monkeypatch.setattr(fb, "_REMOTE_TIMEOUT", 0.5)
    stalled = socket.create_connection(("127.0.0.1", rport), timeout=5)
    try:
        time.sleep(0.1)
        t0 = time.time()
        assert https_call(rport, cert, "/execute", {"action": "get_version"}, token=rtoken)[0] == 200
        assert time.time() - t0 < 0.5
        # and the stalled client is dropped once its time is up
        try:
            assert stalled.recv(1) == b""
        except ConnectionResetError:
            pass
    finally:
        stalled.close()


def test_certificate_names_this_machine_and_the_configured_hosts(remote):
    fb, rport, _, cert = remote
    with socket.create_connection(("127.0.0.1", rport), timeout=5) as raw:
        with tls_context(cert).wrap_socket(raw) as tls:
            names = {v for k, v in tls.getpeercert()["subjectAltName"] if k == "DNS"}
    assert REMOTE_NAME in names and socket.gethostname().lower() in names
    assert len(fb._cert_fingerprint(cert).split(":")) == 32
