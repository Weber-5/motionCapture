import json
import threading
import time
from http.client import HTTPConnection

import pytest

from motioncapture.devices import VIRTUAL
from motioncapture.layout import NAMES
from motioncapture.review import SKELETONS
from motioncapture.studio import OperatorServer, Station


def test_local_api_requires_current_session_and_same_origin(scratch, monkeypatch):
    monkeypatch.chdir(scratch)
    with OperatorServer(Station(scratch, True)) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:

            def request(method, path, body=None, **headers):
                conn = HTTPConnection(server.host, timeout=5)
                try:
                    conn.request(
                        method, path, body=json.dumps(body) if body else None, headers=headers
                    )
                    response = conn.getresponse()
                    return response.status, response.read()
                finally:
                    conn.close()

            auth = {"X-Motion-Session": server.token, "Content-Type": "application/json"}
            assert request("GET", "/")[0] == 200
            assert request("GET", "/api/status")[0] == 403
            for asset in SKELETONS.values():
                path = "/api/" + asset.name
                assert request("GET", path)[0] == 403
                assert request("GET", path, **auth) == (200, asset.read_bytes())
            assert request("GET", "/api/unknown.glb", **auth)[0] == 404
            assert request("GET", "/api/status", Host="example.com", **auth)[0] == 403
            assert request("GET", "/api/status", Origin="null", **auth)[0] == 403
            assert request("GET", "/../.local", **auth)[0] == 404
            assert (
                request(
                    "POST", "/api/action", {"op": "rescan"}, Origin="https://example.org", **auth
                )[0]
                == 403
            )
            status, body = request("GET", "/api/status", **auth)
            assert (
                status == 200 and b"simulation:" not in body and server.token.encode() not in body
            )
            assert json.loads(body)["views"] == {}
            assert request("POST", "/api/action", {"op": "not-real"}, **auth)[0] == 400
            mapping = {"cam01": VIRTUAL[2].id}
            assert (
                request("POST", "/api/action", {"op": "connect", "bindings": mapping}, **auth)[0]
                == 200
            )
            deadline = time.monotonic() + 5
            while not server.station.snapshot()["views"]["cam01"]["live"]:
                assert time.monotonic() < deadline
                time.sleep(0.02)
            view = server.station.rig.views["cam01"]
            status, image = request("GET", "/api/preview/cam01", **auth)
            assert status == 200 and image[:2] == b"\xff\xd8"
            assert (
                request("POST", "/api/action", {"op": "theme", "value": "dark"}, **auth)[0] == 200
            )
            assert request("GET", "/api/preview/cam02", **auth)[0] == 204
            assert view is server.station.rig.views["cam01"]
            assert request("POST", "/api/action", {"op": "leave"}, **auth)[0] == 200
            assert not view.worker.is_alive()
        finally:
            server.shutdown()
            thread.join()
    restored = Station(scratch, True)
    assert restored.theme == "dark" and restored.bindings == mapping and not restored.rig.views


def test_station_allows_one_camera_but_never_records_or_rebinds_it(scratch, monkeypatch):
    monkeypatch.chdir(scratch)
    station = Station(scratch, True)
    try:
        mapping = {"cam03": VIRTUAL[2].id}
        assert not station.action({"op": "connect", "bindings": mapping})["ready"]
        with pytest.raises(ValueError, match="four"):
            station.rig.start(scratch / "missing", "motion")
        with pytest.raises(ValueError, match="Close"):
            station.action({"op": "connect", "bindings": dict(zip(NAMES, [d.id for d in VIRTUAL]))})
        assert not (scratch / "missing").exists()
        station.action({"op": "disconnect"})
        assert not station.snapshot()["views"]
    finally:
        station.close()


def test_cancel_recording_releases_devices_before_reconnect(scratch, monkeypatch):
    from motioncapture.recording import INCOMPLETE, MANIFEST
    from motioncapture.simulation import SimulatedCamera

    monkeypatch.chdir(scratch)
    released = []
    monkeypatch.setattr(SimulatedCamera, "close", lambda camera: released.append(camera.index))
    station = Station(scratch, True)
    connect = {"op": "connect", "bindings": dict(zip(NAMES, [d.id for d in VIRTUAL]))}

    def ready():
        deadline = time.monotonic() + 5
        while not station.snapshot()["ready"]:
            assert time.monotonic() < deadline
            time.sleep(0.02)

    try:
        station.action(connect)
        ready()
        workers = [v.worker for v in station.rig.views.values()]
        station.action({"op": "mark", "slot": "cam01", "point": [315, 240]})
        take = station.action({"op": "start", "stage": "motion"})["current"]["id"]
        result = station.action({"op": "cancel-recording"})
        assert sorted(released) == [0, 1, 2, 3]
        assert not any(t.is_alive() for t in workers)
        assert result["views"] == {} and not result["ready"] and result["rois"] == {}
        assert result["current"] is None and result["recording"] is None
        assert not (station.takes / take / MANIFEST).exists()
        assert b"cancelled" in (station.takes / take / INCOMPLETE).read_bytes()
        station.action(connect)
        ready()
        with pytest.raises(ValueError, match="No active recording"):
            station.action({"op": "cancel-recording"})
        assert station.snapshot()["ready"]
    finally:
        station.close()
