import json

import pytest
from fastapi.testclient import TestClient

from obdruid.core import ConnectionSettings, ObdSession
from obdruid.core import recording
from obdruid.core.storage import Storage
from obdruid.web.server import create_app


@pytest.fixture(scope="module")
def recorded(tmp_path_factory):
    """Record a short session with the simulator, return the file and what was read."""
    directory = tmp_path_factory.mktemp("recordings")
    s = ObdSession(ConnectionSettings(simulate=True, record=str(directory)))
    s.connect()
    path = s.recording_path
    seen = {
        "vin": s.vin(),
        "codes": sorted(d.code for d in s.read_dtcs().stored),
        "readings": {r.key: r.value for r in s.read(["RPM", "COOLANT_TEMP", "OBD_COMPLIANCE"])},
        "did": s.read_did("22DD04", "7E0").data,
    }
    s.close()
    return path, seen


def test_recording_file(recorded):
    path, _ = recorded
    data = json.loads(path.read_text())
    assert data["format"] == 1 and data["program"].startswith("OBDruid ")
    commands = [e["cmd"] for e in data["exchanges"]]
    assert "ATZ" in commands and any(c.startswith("ATSH") for c in commands)
    assert not any(line.startswith(">") for e in data["exchanges"] for line in e["lines"])


def test_load_summary(recorded):
    path, _ = recorded
    rec = recording.load(path)
    summary = rec.summary()
    assert summary["protocol"] == "ISO 15765-4 (CAN 11/500)"
    assert summary["requests"] > 5
    assert ("7DF", "0100") in rec.answers
    assert ("7E0", "22DD04") in rec.answers          # addressed request, kept under its address
    assert not any(cmd.endswith("1") and len(cmd) % 2 for _, cmd in rec.answers)   # fast mode suffix gone


def test_replay_gives_back_what_was_recorded(recorded):
    path, seen = recorded
    s = ObdSession(ConnectionSettings(replay=str(path)))
    s.connect()
    try:
        assert s.simulated and s.replay_name == path.name
        assert s.adapter_info().protocol_id == "6"
        assert s.vin() == seen["vin"]
        assert sorted(d.code for d in s.read_dtcs().stored) == seen["codes"]
        again = {r.key: r.value for r in s.read(["RPM", "COOLANT_TEMP", "OBD_COMPLIANCE"])}
        assert again == seen["readings"]
        assert s.read_did("22DD04", "7E0").data == seen["did"]
        assert not s.read_did("22DD04", "7E1").ok          # never asked at that address
        (missing,) = s.read(["FUEL_RATE"])                   # never asked in the recording
        assert missing.value is None
    finally:
        s.close()


def _write(tmp_path, exchanges):
    path = tmp_path / "car.json"
    path.write_text(json.dumps({"format": 1, "exchanges": exchanges}))
    return path


def test_answers_play_in_turn(tmp_path):
    path = _write(tmp_path, [
        {"t": 0, "cmd": "010C1", "lines": ["7E8 04 41 0C 0B 00"]},
        {"t": 1, "cmd": "", "lines": ["7E8 04 41 0C 0C 00"]},    # bare CR = repeat
        {"t": 2, "cmd": "ATSH18DA10F1", "lines": ["OK"]},
        {"t": 3, "cmd": "22F190", "lines": ["18DAF110 03 7F 22 31"]},
        {"t": 4, "cmd": "ATDPN", "lines": ["A7"]},
        {"t": 5, "cmd": "\x7f\x7f", "lines": ["?"]},             # baud rate detection
    ])
    rec = recording.load(path)
    assert rec.answers[("7DF", "010C")] == [["7E8 04 41 0C 0B 00"], ["7E8 04 41 0C 0C 00"]]
    assert ("18DA10F1", "22F190") in rec.answers
    assert rec.protocol == "ISO 15765-4 (CAN 29/500)"
    emu = recording.ReplayEmulator(rec)
    try:
        assert emu._obd("010C") == ["7E8 04 41 0C 0B 00"]
        assert emu._obd("010C") == ["7E8 04 41 0C 0C 00"]
        assert emu._obd("010C") == ["7E8 04 41 0C 0B 00"]     # loops
        assert emu._at("SH18DA10F1") == ["OK"]
        assert emu._obd("22F190") == ["18DAF110 03 7F 22 31"]
        assert emu._obd("0105") == ["NO DATA"]
        assert emu._at("DPN") == ["A7"]
    finally:
        emu.stop()


@pytest.mark.parametrize("content", ["not json", json.dumps({"format": 2, "exchanges": []}),
                                     json.dumps({"format": 1, "exchanges": [{"cmd": "ATZ", "lines": []}]})])
def test_bad_recordings(tmp_path, content):
    path = tmp_path / "bad.json"
    path.write_text(content)
    with pytest.raises(recording.RecordingError):
        recording.load(path)


@pytest.mark.parametrize("name", ["../vehicles.json", ".hidden.json", "a/b.json", "x.txt", ""])
def test_find_refuses_bad_names(tmp_path, name):
    with pytest.raises(recording.RecordingError):
        recording.find(tmp_path, name)


def test_replay_has_its_own_profile(tmp_path):
    storage = Storage(tmp_path)
    sim = storage.select_for_vin("SIM1", simulated=True)
    replay = storage.select_for_vin(None, simulated=True, replay=True)
    assert replay["name"] == "Replay" and replay["replay"] and replay["simulator"]
    assert replay["id"] != sim["id"]
    assert storage.select_for_vin("SIM1", simulated=True)["id"] == sim["id"]
    assert storage.select_for_vin(None, simulated=True, replay=True)["id"] == replay["id"]


def test_web_record_and_replay(recorded, tmp_path, monkeypatch):
    monkeypatch.setenv("OBDRUID_DATA", str(tmp_path))
    app = create_app(ConnectionSettings(), connect=False)
    with TestClient(app) as c:
        assert c.get("/api/recordings").json() == {"recordings": []}
        r = c.post("/api/connect", json={"simulate": True, "record": True})
        assert r.status_code == 200
        name = r.json()["recording"]
        assert name and name.endswith(".json")
        busy = c.get("/api/recordings").json()["recordings"]
        assert busy[0]["name"] == name and busy[0]["in_use"]
        assert c.delete(f"/api/recordings/{name}").status_code == 409
        c.post("/api/disconnect")

        listed = c.get("/api/recordings").json()["recordings"]
        assert [r["name"] for r in listed] == [name] and not listed[0]["in_use"]
        assert c.get(f"/api/recordings/{name}").json()["format"] == 1

        r = c.post("/api/connect", json={"replay": name})
        assert r.status_code == 200
        body = r.json()
        assert body["settings"]["replay"] == name and body["vehicle"]["name"] == "Replay"
        c.post("/api/disconnect")

        assert c.post("/api/connect", json={"replay": "nope.json"}).status_code == 404
        assert c.delete(f"/api/recordings/{name}").json() == {"recordings": []}


# ------------------------------------------------------------------ a real car: Fiat Grande Punto, CAN 29 bit
PUNTO = __import__("pathlib").Path(__file__).parent / "data" / "fiat-grande-punto.json"


@pytest.fixture(scope="module")
def punto():
    s = ObdSession(ConnectionSettings(replay=str(PUNTO)))
    s.connect()
    yield s
    s.close()


def test_punto_connection(punto):
    info = punto.adapter_info()
    assert info.protocol_id == "7" and "29/500" in info.protocol
    assert info.elm_version == "ELM327 v2.3"
    assert punto.vin() is None                       # 09 02 answers with spaces only
    assert punto.fingerprint()["ecus"] == ["10"]     # engine ECU answers from 18DAF110


def test_punto_values(punto):
    values = {r.key: r.value for r in punto.read(["RPM", "COOLANT_TEMP", "INTAKE_PRESSURE", "LONG_FUEL_TRIM_1"])}
    assert 600 < values["RPM"] < 800
    assert values["COOLANT_TEMP"] == 77
    assert values["INTAKE_PRESSURE"] == 31
    # the ECU really sends 0x16 here: decoded by the OBD-II formula it is far outside what a running engine
    # can have - kept as a known quirk of this car, see the recording
    assert values["LONG_FUEL_TRIM_1"] == pytest.approx(-82.8, abs=0.1)


def test_punto_codes_and_monitors(punto):
    report = punto.read_dtcs()
    assert [d.code for d in report.stored] == ["P0300"]
    status = punto.status()
    assert not status.mil and all(t.complete for t in status.readiness if t.available)
    assert punto.read_monitors().count("pass") == 2
