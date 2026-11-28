"""Guessing the make of a car from what it says over OBD-II - mostly for cars that report no VIN.

The evidence, from the strongest:
- the VIN (service 09 02), when the car gives one: the manufacturer code (WMI) names the make;
- calibration IDs (09 04) and the ECU name (09 0A): many makers number their engine software or control
  units in their own way (Toyota 89661-..., Honda 37820-..., VW ...906...), and some name the ECU's
  supplier (Bosch, Magneti Marelli, Siemens/Continental);
- the protocol and the address the engine ECU answers from: 29 bit CAN with the engine at 18DAF110 is
  typical for the Fiat group, J1850 PWM for older American Fords...

Everything except the VIN is a hint, never proof: the result is a list of candidates with the reasons,
and the user picks (or types) the make and model, which is stored in the vehicle profile.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Callable, Optional

from .vin import decode as vin_decode

STRONG, MEDIUM, WEAK = "high", "medium", "low"
_WEIGHT = {STRONG: 3, MEDIUM: 2, WEAK: 1}

# (pattern in a calibration ID or ECU name, make(s), confidence, reason)
ID_RULES: list[tuple[str, tuple[str, ...], str, str]] = [
    (r"8966[13]-?\w", ("Toyota", "Lexus"), MEDIUM, "Toyota engine ECU part number (89661/89663)"),
    (r"3782[05]-?\w", ("Honda",), MEDIUM, "Honda engine ECU part number (37820/37805)"),
    (r"391[0-9]{2}-?\w", ("Hyundai", "Kia"), MEDIUM, "Hyundai/Kia engine ECU part number (391xx)"),
    (r"23710-?\w|^MEC\d", ("Nissan",), MEDIUM, "Nissan engine ECU numbering (23710 / MEC)"),
    (r"\w{4}-?18-?881", ("Mazda",), MEDIUM, "Mazda engine ECU part number (..-18-881)"),
    (r"22611-?\w", ("Subaru",), MEDIUM, "Subaru engine ECU part number (22611)"),
    (r"1860[AB]\d", ("Mitsubishi",), MEDIUM, "Mitsubishi engine ECU part number (1860A/B)"),
    (r"12A650", ("Ford",), MEDIUM, "Ford PCM part number (12A650)"),
    (r"^[0-9][0-9A-Z]{2}906\d{3}", ("Volkswagen", "Audi", "Škoda", "SEAT"), MEDIUM,
     "VW group engine ECU part number (...906...)"),
    (r"^8200\d{6}|^2371[0-9]\d{5}", ("Renault", "Dacia"), MEDIUM, "Renault part number (8200... / 2371...)"),
    (r"^9[68]\d{6}80$", ("Peugeot", "Citroën"), MEDIUM, "PSA part number (96...80 / 98...80)"),
    (r"^A\d{10}", ("Mercedes-Benz",), MEDIUM, "Mercedes-Benz part number (A + 10 digits)"),
    (r"^1037\d{6}|^0261[A-Z0-9]\d{5}", (), WEAK, "Bosch engine ECU (used by many makes)"),
    (r"^5W[KPS]\d", (), WEAK, "Siemens/Continental engine ECU (used by many makes)"),
    (r"MARELLI|^IAW|^MM\d", ("Fiat", "Alfa Romeo", "Lancia"), WEAK,
     "Magneti Marelli engine ECU (mostly Fiat group, also others)"),
]

# protocol number -> (make(s), confidence, reason); CAN 11 bit says nothing - nearly every car uses it
PROTOCOL_RULES = {
    "1": (("Ford", "Lincoln", "Mercury"), MEDIUM, "SAE J1850 PWM: older American Ford"),
    "2": (("Chevrolet", "GMC", "Chrysler", "Dodge", "Jeep"), MEDIUM, "SAE J1850 VPW: older American GM or Chrysler"),
}
# engine ECU address on 29 bit CAN (the xx of 18DAF1xx) -> hint
CAN29_ENGINE_RULES = {
    "10": (("Fiat", "Alfa Romeo", "Lancia", "Abarth", "Jeep"), MEDIUM,
           "29 bit CAN with the engine ECU at 18DAF110: typical for the Fiat group (also some Opel, Suzuki "
           "and Ford Ka with Fiat engines)"),
}
OTHER_PROTOCOLS = {
    "3": "ISO 9141-2: a car from before about 2008, often European or Asian",
    "4": "KWP2000: a car from before about 2008, often European or Korean",
    "5": "KWP2000: a car from before about 2008, often European or Korean",
    "7": "29 bit CAN: less common than 11 bit; used by e.g. the Fiat group and some GM and Mazda models",
    "9": "29 bit CAN: less common than 11 bit",
}


@dataclass
class Reason:
    why: str            # fixed English text (translated by the web UI's dictionary)
    value: str = ""     # what was read from the car, shown as is

    def __str__(self) -> str:
        return f"{self.why}: {self.value}" if self.value else self.why


@dataclass
class Candidate:
    make: str                           # the most likely make of the group
    confidence: str
    reasons: list[Reason] = field(default_factory=list)
    score: int = 0
    makes: list[str] = field(default_factory=list)   # makes the same evidence points to, `make` first


@dataclass
class ModelGuess:
    vin: Optional[str]
    year: Optional[int]                 # model year from the VIN (an estimate)
    protocol: str                       # protocol number
    protocol_name: str
    ecus: list[str]                     # modules that answered (11 bit: 7E8... / 29 bit: 10, 18...)
    calibration_ids: list[str]
    ecu_names: list[str]
    candidates: list[Candidate]
    notes: list[Reason]

    def to_dict(self) -> dict:
        data = asdict(self)
        for c in data["candidates"]:
            c.pop("score", None)
        return data


def _ascii(data: bytes) -> list[str]:
    """Strings of a service 09 answer (16 or 20 byte fields, NUL / space padded)."""
    text = bytes(b if 32 <= b < 127 else 0 for b in data).decode("ascii")
    return [part.strip() for part in text.split("\0") if part.strip()]


def read_strings(raw: Callable[[str], list[bytes]], pid: int, size: int) -> list[str]:
    """Calibration IDs (09 04, 16 bytes each) or ECU names (09 0A, 20 bytes) of all answering modules."""
    out: list[str] = []
    for data in raw(f"09{pid:02X}"):
        if len(data) < 3 or data[0] != 0x49 or data[1] != pid:
            continue
        body = data[3:]      # 49 <pid> <count>
        for i in range(0, len(body), size):
            out += [s for s in _ascii(body[i:i + size]) if s not in out]
    return out


def guess(vin: Optional[str], protocol: str, protocol_name: str, ecus: list[str],
          calibration_ids: list[str], ecu_names: list[str]) -> ModelGuess:
    found: dict[str, Candidate] = {}
    notes: list[Reason] = []

    def add(makes: tuple[str, ...], confidence: str, why: str, value: str = "") -> None:
        for make in makes:
            c = found.setdefault(make, Candidate(make, confidence))
            c.reasons.append(Reason(why, value))
            c.score += _WEIGHT[confidence]
            if _WEIGHT[confidence] > _WEIGHT[c.confidence]:
                c.confidence = confidence

    info = vin_decode(vin)
    if info and info.manufacturer:
        for make in info.manufacturer.split("/"):
            add((make,), STRONG, "VIN: manufacturer code", info.wmi)
    for text in calibration_ids + ecu_names:
        for pattern, makes, confidence, reason in ID_RULES:
            if re.search(pattern, text.upper()):
                if makes:
                    add(makes, confidence, reason, text)
                else:
                    notes.append(Reason(reason, text))
    if protocol in PROTOCOL_RULES:
        add(*PROTOCOL_RULES[protocol])
    if protocol in ("7", "9"):
        for ecu in ecus:
            if ecu in CAN29_ENGINE_RULES:
                add(*CAN29_ENGINE_RULES[ecu])
    if protocol in OTHER_PROTOCOLS:
        notes.append(Reason(OTHER_PROTOCOLS[protocol]))
    if not found:
        notes.append(Reason("Nothing points to a make: the car uses the common standard and its IDs follow no "
                            "known pattern. Enter the make and model yourself."))
    # makes with exactly the same evidence are one candidate ("Fiat / Alfa Romeo / ..."), in the rules' order
    groups: dict[tuple, Candidate] = {}
    for c in found.values():
        key = (c.confidence, c.score, tuple((r.why, r.value) for r in c.reasons))
        if key in groups:
            groups[key].makes.append(c.make)
        else:
            c.makes = [c.make]
            groups[key] = c
    candidates = sorted(groups.values(), key=lambda c: -c.score)   # stable: equal scores keep the rules' order
    return ModelGuess(vin, info.year if info else None, protocol, protocol_name, ecus, calibration_ids, ecu_names,
                      candidates, notes)
