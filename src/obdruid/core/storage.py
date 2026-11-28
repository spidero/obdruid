"""Files kept between runs: vehicle profiles, dashboard layouts and history records.

Everything is plain JSON under one data directory:

    vehicles.json                      profiles + the active one
    vehicles/<id>/dashboard.json       dashboard layout of that vehicle
    vehicles/<id>/history/<id>.json    health reports, pre-clear backups, trips
    recordings/<date>.json             adapter traffic recorded from a car (core/recording.py)

The directory is $OBDRUID_DATA, or $XDG_DATA_HOME/obdruid, or ~/.local/share/obdruid
(on Windows: %APPDATA%\\OBDruid, on macOS: ~/Library/Application Support/OBDruid).
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

FUELS = ("petrol", "diesel", "lpg")
KINDS = ("health", "battery", "dtc-backup", "trip")
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


def default_data_dir() -> Path:
    for var in ("OBDRUID_DATA", "OBD_TOOL_DATA"):  # OBD_TOOL_DATA: name used before the rename to OBDruid
        if os.environ.get(var):
            return Path(os.environ[var])
    if os.name == "nt":  # Windows: %APPDATA%\\OBDruid
        return Path(os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Roaming")) / "OBDruid"
    if sys.platform == "darwin":  # macOS: ~/Library/Application Support/OBDruid
        return Path(os.path.expanduser("~")) / "Library" / "Application Support" / "OBDruid"
    base = Path(os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share"))
    new, old = base / "obdruid", base / "obd-tool"
    if not new.exists() and old.is_dir():
        try:
            old.rename(new)  # keep vehicles, history and the supporter key from obd-tool
        except OSError:
            return old
    return new


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class StorageError(ValueError):
    """Bad id or missing record/vehicle."""


class Storage:
    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root) if root else default_data_dir()
        self._lock = threading.RLock()

    @property
    def recordings_dir(self) -> Path:
        """Recorded adapter traffic, see core/recording.py."""
        return self.root / "recordings"

    @property
    def pidsets_dir(self) -> Path:
        """The user's own PID set files (manufacturer parameters), see core/custom_pids.py."""
        return self.root / "pidsets"

    def save_pidset(self, set_id: str, text: str) -> Path:
        """Store an already validated PID set file under its id."""
        with self._lock:
            self.pidsets_dir.mkdir(parents=True, exist_ok=True)
            path = self.pidsets_dir / f"{self._check_id(set_id)}.toml"
            path.write_text(text, encoding="utf-8")
            return path

    def delete_pidset(self, set_id: str) -> None:
        with self._lock:
            path = self.pidsets_dir / f"{self._check_id(set_id)}.toml"
            if not path.is_file():
                raise StorageError("Unknown PID set")
            path.unlink()

    # ------------------------------------------------------------------ low level
    def _read(self, path: Path, fallback: Any) -> Any:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return fallback

    def _write(self, path: Path, data: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)  # atomic: a crash never leaves a half written file

    @staticmethod
    def _check_id(value: str) -> str:
        if not _ID_RE.match(value or ""):
            raise StorageError(f"Invalid id: {value!r}")
        return value

    # ------------------------------------------------------------------ vehicles
    def _load(self) -> dict:
        data = self._read(self.root / "vehicles.json", {})
        data.setdefault("vehicles", [])
        data.setdefault("active", None)
        return data

    def _save(self, data: dict) -> None:
        self._write(self.root / "vehicles.json", data)

    def vehicles(self) -> list[dict]:
        with self._lock:
            return self._load()["vehicles"]

    def active(self) -> dict:
        """The active vehicle; a default profile is created on first use."""
        with self._lock:
            data = self._load()
            for v in data["vehicles"]:
                if v["id"] == data["active"]:
                    return v
            if data["vehicles"]:
                data["active"] = data["vehicles"][0]["id"]
                self._save(data)
                return data["vehicles"][0]
            return self.create("My car")

    def get(self, vehicle_id: str) -> dict:
        for v in self.vehicles():
            if v["id"] == vehicle_id:
                return v
        raise StorageError("Unknown vehicle")

    def create(self, name: str, vin: Optional[str] = None, fuel: str = "petrol", notes: str = "",
               activate: bool = True) -> dict:
        with self._lock:
            data = self._load()
            vehicle = {"id": uuid.uuid4().hex[:8], "name": (name or "").strip() or "My car", "vin": vin or None,
                       "fuel": fuel if fuel in FUELS else "petrol", "notes": notes or "", "created": _now(),
                       "connection": None}
            data["vehicles"].append(vehicle)
            if activate or not data["active"]:
                data["active"] = vehicle["id"]
            self._save(data)
            return vehicle

    def update(self, vehicle_id: str, **changes) -> dict:
        with self._lock:
            data = self._load()
            for v in data["vehicles"]:
                if v["id"] != vehicle_id:
                    continue
                for key in ("name", "vin", "fuel", "notes", "connection", "pidsets", "pid_probe", "fingerprint",
                            "make", "model", "year"):
                    if key in changes and changes[key] is not None:
                        v[key] = changes[key]
                if v["fuel"] not in FUELS:
                    v["fuel"] = "petrol"
                v["name"] = str(v["name"]).strip() or "My car"
                self._save(data)
                return v
        raise StorageError("Unknown vehicle")

    def activate(self, vehicle_id: str) -> dict:
        with self._lock:
            data = self._load()
            for v in data["vehicles"]:
                if v["id"] == vehicle_id:
                    data["active"] = vehicle_id
                    self._save(data)
                    return v
        raise StorageError("Unknown vehicle")

    def delete(self, vehicle_id: str) -> None:
        """Remove a profile with its dashboard and history."""
        import shutil

        with self._lock:
            self._check_id(vehicle_id)
            data = self._load()
            if not any(v["id"] == vehicle_id for v in data["vehicles"]):
                raise StorageError("Unknown vehicle")
            data["vehicles"] = [v for v in data["vehicles"] if v["id"] != vehicle_id]
            if data["active"] == vehicle_id:
                data["active"] = data["vehicles"][0]["id"] if data["vehicles"] else None
            self._save(data)
            shutil.rmtree(self._dir(vehicle_id), ignore_errors=True)

    def select_for_vin(self, vin: Optional[str], simulated: bool = False, port: Optional[str] = None,
                       fingerprint: Optional[dict] = None, replay: bool = False) -> dict:
        """Pick (and activate) the profile for the connected car.

        The simulator always gets its own "Simulator" profile, so test data never lands
        in a real car's history; a played back recording (`replay`, also `simulated`) gets the "Replay"
        one. A real car with a VIN gets the profile with that VIN,
        else the active one if it has no VIN and no history yet (it adopts the VIN), else a
        new profile – a profile that already holds another car's history never adopts a VIN.

        A real car without a VIN is told apart by its `fingerprint` (protocol, answering modules,
        supported PIDs – see vehicle_id): it gets the profile without a VIN with the same
        fingerprint; else, among the profiles whose fingerprint does not say "another car", the
        one that last connected through the same `port`, else the active profile, else the only
        one; else a new profile. A profile with a VIN never receives a car that reports none.
        The chosen profile remembers the fingerprint.
        """
        vehicle = self._select(vin, simulated, port, fingerprint, replay)
        if fingerprint and not vehicle.get("simulator") and vehicle.get("fingerprint") != fingerprint:
            vehicle = self.update(vehicle["id"], fingerprint=fingerprint)
        return vehicle

    def _select(self, vin: Optional[str], simulated: bool, port: Optional[str], fingerprint: Optional[dict],
                replay: bool = False) -> dict:
        with self._lock:
            everyone = self.vehicles()
            if simulated:
                for v in everyone:
                    if v.get("simulator") and bool(v.get("replay")) == replay:
                        return self.activate(v["id"])
                vehicle = self.create("Replay" if replay else "Simulator", vin=None if replay else vin)
                return self._flag_simulator(vehicle["id"], replay)
            real = [v for v in everyone if not v.get("simulator")]
            active = self.active()
            if active.get("simulator"):  # coming back from the simulator
                active = self.activate(real[0]["id"]) if real else self.create("My car")
            if not vin:
                return self._select_without_vin(real, active, port, fingerprint)
            for v in real:
                if v.get("vin") == vin:
                    return self.activate(v["id"])
            if not active.get("vin") and not self.records(active["id"]):
                return self.update(active["id"], vin=vin)
            from .vin import decode

            info = decode(vin)
            return self.create((info and info.label) or f"Car {vin[-6:]}", vin=vin)

    def _select_without_vin(self, real: list[dict], active: dict, port: Optional[str],
                            fingerprint: Optional[dict] = None) -> dict:
        from .vehicle_id import same_car

        no_vin = [v for v in real if not v.get("vin")]
        if fingerprint:
            same = [v for v in no_vin if same_car(v.get("fingerprint"), fingerprint)]
            if same:
                on_port = [v for v in same if port and (v.get("connection") or {}).get("port") == port]
                chosen = (on_port or ([active] if active in same else []) or same)[0]
                return self.activate(chosen["id"])
            # profiles of other cars are out; the ones never fingerprinted may still be this car,
            # unless the protocol they were used with says otherwise
            no_vin = [v for v in no_vin if not self._other_car(v, fingerprint)]
        if port:
            for v in no_vin:
                if (v.get("connection") or {}).get("port") == port:
                    return self.activate(v["id"])
        if not active.get("vin") and not self._other_car(active, fingerprint):
            return active
        if len(no_vin) == 1:
            return self.activate(no_vin[0]["id"])
        return self.create("Car without VIN")

    def _other_car(self, vehicle: dict, fingerprint: Optional[dict]) -> bool:
        """True when the profile surely belongs to another car than the one with this fingerprint: the
        fingerprints differ, or - for a profile from before fingerprints - the protocol of its last
        connection or of its saved reports is not the car's protocol."""
        from .vehicle_id import protocol_id, same_car

        if not fingerprint:
            return False
        verdict = same_car(vehicle.get("fingerprint"), fingerprint)
        if verdict is not None:
            return not verdict
        wanted = str(fingerprint.get("protocol") or "")
        if not wanted:
            return False
        used = {str((vehicle.get("connection") or {}).get("protocol") or "")}
        for meta in self.records(vehicle["id"], "health"):
            try:
                data = self.record(vehicle["id"], meta["id"]).get("data") or {}
            except StorageError:
                continue
            used.add(protocol_id((data.get("vehicle") or {}).get("protocol")))
        used.discard("")
        return bool(used) and wanted not in used

    def _flag_simulator(self, vehicle_id: str, replay: bool = False) -> dict:
        data = self._load()
        for v in data["vehicles"]:
            if v["id"] == vehicle_id:
                v["simulator"] = True
                if replay:
                    v["replay"] = True
                self._save(data)
                return v
        raise StorageError("Unknown vehicle")

    def _dir(self, vehicle_id: str) -> Path:
        return self.root / "vehicles" / self._check_id(vehicle_id)

    # ------------------------------------------------------------------ dashboard
    def dashboard(self, vehicle_id: str) -> Optional[dict]:
        return self._read(self._dir(vehicle_id) / "dashboard.json", None)

    def save_dashboard(self, vehicle_id: str, layout: dict) -> dict:
        with self._lock:
            self._write(self._dir(vehicle_id) / "dashboard.json", layout)
            return layout

    # ------------------------------------------------------------------ history
    def add_record(self, vehicle_id: str, kind: str, summary: str, data: dict) -> dict:
        """Store a record; returns its metadata (id, kind, created, summary)."""
        if kind not in KINDS:
            raise StorageError(f"Unknown record kind: {kind}")
        with self._lock:
            created = _now()
            stamp = created.replace("-", "").replace(":", "").replace("T", "-")
            folder = self._dir(vehicle_id) / "history"
            record_id, n = f"{stamp}-{kind}", 1
            while (folder / f"{record_id}.json").exists():
                n += 1
                record_id = f"{stamp}-{kind}-{n}"
            meta = {"id": record_id, "kind": kind, "created": created, "summary": summary}
            self._write(folder / f"{record_id}.json", {**meta, "data": data})
            return meta

    def records(self, vehicle_id: str, kind: Optional[str] = None) -> list[dict]:
        """Metadata of the vehicle's records, newest first."""
        folder = self._dir(vehicle_id) / "history"
        out = []
        for path in folder.glob("*.json") if folder.is_dir() else []:
            record = self._read(path, None)
            if not isinstance(record, dict) or (kind and record.get("kind") != kind):
                continue
            out.append({k: record.get(k) for k in ("id", "kind", "created", "summary")})
        # ids of records made in the same second end with -2, -3...: order those by length too
        out.sort(key=lambda r: (r["created"] or "", len(r["id"] or ""), r["id"] or ""), reverse=True)
        return out

    def record(self, vehicle_id: str, record_id: str) -> dict:
        record = self._read(self._dir(vehicle_id) / "history" / f"{self._check_id(record_id)}.json", None)
        if not isinstance(record, dict):
            raise StorageError("Unknown record")
        return record

    def record_path(self, vehicle_id: str, record_id: str) -> Path:
        return self._dir(vehicle_id) / "history" / f"{self._check_id(record_id)}.json"

    def delete_record(self, vehicle_id: str, record_id: str) -> None:
        path = self.record_path(vehicle_id, record_id)
        if not path.exists():
            raise StorageError("Unknown record")
        path.unlink()
