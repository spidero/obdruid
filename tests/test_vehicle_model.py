import json
import pathlib

import pytest
from fastapi.testclient import TestClient

from obdruid.core import ConnectionSettings, ObdSession, custom_pids, vehicle_model
from obdruid.core.vehicle_model import guess, read_strings
from obdruid.web.server import create_app

PL = json.loads((pathlib.Path(__file__).parents[1] / "src/obdruid/web/static/pl.json").read_text(encoding="utf-8"))
PUNTO = pathlib.Path(__file__).parent / "data" / "fiat-grande-punto.json"


def makes(g):
    return [c.make for c in g.candidates]


def test_vin_is_the_strongest_hint():
    g = guess("WF0XXXTTFXDM00001", "6", "ISO 15765-4 (CAN 11/500)", ["7E8"], [], [])
    assert makes(g)[0] == "Ford" and g.candidates[0].confidence == "high" and g.year == 2013


@pytest.mark.parametrize("calid, make", [
    ("89661-0D290", "Toyota"), ("37820-RNA-A63", "Honda"), ("39110-2B000", "Hyundai"), ("LF4J-18-881", "Mazda"),
    ("03C906056AB", "Volkswagen"), ("7G91-12A650-XB", "Ford"), ("8200661124", "Renault"), ("9663268380", "Peugeot"),
])
def test_part_numbers(calid, make):
    g = guess(None, "6", "", ["7E8"], [calid], [])
    assert any(make in c.makes for c in g.candidates)
    assert any(r.value == calid for c in g.candidates for r in c.reasons)


def test_supplier_only_is_a_note():
    g = guess(None, "6", "", ["7E8"], ["1037394113"], [])
    assert not g.candidates and any("Bosch" in n.why for n in g.notes)


def test_fiat_on_29_bit_can():
    g = guess(None, "7", "ISO 15765-4 (CAN 29/500)", ["10"], [], [])
    assert len(g.candidates) == 1 and makes(g) == ["Fiat"]       # one candidate for the whole group, Fiat first
    assert g.candidates[0].makes[:3] == ["Fiat", "Alfa Romeo", "Lancia"] and g.candidates[0].confidence == "medium"


def test_nothing_known():
    g = guess(None, "6", "", ["7E8"], ["SIM-CAL-0001"], [])
    assert not g.candidates and g.notes


def test_read_strings_splits_fields():
    answer = bytes([0x49, 0x04, 0x02]) + b"CAL-A".ljust(16, b"\0") + b"CAL-B".ljust(16, b"\0")
    assert read_strings(lambda cmd: [answer, bytes([0x7F, 0x09, 0x12])], 0x04, 16) == ["CAL-A", "CAL-B"]
    name = bytes([0x49, 0x0A, 0x01]) + b"ECM\0-EngineControl".ljust(20, b"\0")
    assert read_strings(lambda cmd: [name], 0x0A, 20) == ["ECM", "-EngineControl"]


def test_simulator_and_punto():
    with ObdSession(ConnectionSettings(simulate=True)) as s:
        g = s.identify_model()
        assert g.calibration_ids == ["SIM-CAL-0001"] and "ECM" in g.ecu_names
        assert g.vin == "SIM1234567890ABCD" and g.protocol == "6"
    with ObdSession(ConnectionSettings(replay=str(PUNTO))) as s:
        g = s.identify_model()
        assert g.vin is None and g.ecus == ["10"] and "Fiat" in makes(g)


def test_set_suggested_by_the_make_of_a_car_without_vin():
    sets = {s.id: s for s in custom_pids.load_sets(pathlib.Path("/nonexistent"))[0]}
    vw = sets["vw-group"]
    assert vw.suggested_for(None, None, "petrol", "Škoda")
    assert not vw.suggested_for(None, None, "petrol", "Fiat")
    assert not vw.suggested_for(None, None, "petrol", None)
    assert not vw.suggested_for("WF0XXXTTFXDM00001", None, "petrol", "Škoda")   # a VIN outranks the profile
    assert sets["gm-usa"].suggested_for(None, None, "petrol", "Chevrolet")


def test_web_model_and_profile(tmp_path, monkeypatch):
    monkeypatch.setenv("OBDRUID_DATA", str(tmp_path))
    with TestClient(create_app(ConnectionSettings(simulate=True), connect=False)) as c:
        assert c.post("/api/connect", json={"simulate": True}).status_code == 200
        g = c.get("/api/vehicle/model").json()
        assert g["calibration_ids"] == ["SIM-CAL-0001"] and isinstance(g["notes"][0]["why"], str)
        vid = c.get("/api/state").json()["vehicle"]["id"]
        v = c.put(f"/api/vehicles/{vid}", json={"make": "Fiat", "model": "Grande Punto", "year": 2008}).json()
        assert (v["make"], v["model"], v["year"]) == ("Fiat", "Grande Punto", 2008)


def test_reasons_are_translated():
    texts = [r[3] for r in vehicle_model.ID_RULES] + [r[2] for r in vehicle_model.PROTOCOL_RULES.values()]
    texts += [r[2] for r in vehicle_model.CAN29_ENGINE_RULES.values()] + list(vehicle_model.OTHER_PROTOCOLS.values())
    texts += [n.why for n in guess(None, "6", "", [], [], []).notes] + ["VIN: manufacturer code"]
    assert [t for t in texts if t not in PL["strings"]] == []
