"""OBS-01: a responsive local receiver returns its previous acknowledgement."""
from pathlib import Path
import runpy
import socket
from unittest.mock import patch


def main():
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    qa = runpy.run_path(str(Path(__file__).with_name("e1-obs-check.py")))
    deliver = qa["deliver"]
    health = qa["monitoring"].service_health
    ready = health(live=True, db=True, queue=True, optional=True)
    stalled = health(live=True, db=True, queue=False, optional=True)
    assert ready["alerts"] == [] and stalled["alerts"] == ["QUEUE"]

    # Keep the socket open. Only replace the second acknowledgement on the wire.
    send, recv = socket.socket.sendall, socket.socket.recv
    produced, received = [], []

    def stale_reply(sock, data):
        if len(data) == 32:
            produced.append(data)
            data = produced[0]
        return send(sock, data)

    def observe(sock, size):
        data = recv(sock, size)
        if len(data) == 32:
            received.append(data)
        return data

    with patch.object(socket.socket, "sendall", stale_reply), patch.object(socket.socket, "recv", observe):
        try:
            deliver({"before": ready, "failure": stalled})
        except AssertionError:
            assert len(produced) == 2 and produced[0] != produced[1]
            assert received == [produced[0], produced[0]]
        else:
            raise AssertionError("Stale reply accepted")

    retry = deliver({"failure": stalled, "restored": ready})
    assert retry["acknowledged"] == 2 and retry["alert_frames"] == 1
    assert retry["received"] == {"failure": ["QUEUE"], "restored": []}
    assert not retry["operator_notified"]
    print("PASS stale reply rejected, explicit retry and recovery acknowledged 2/2")


if __name__ == "__main__":
    main()
