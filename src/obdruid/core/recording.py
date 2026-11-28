"""Recording what a real car answers, and playing it back without the car.

Recording happens on the adapter level: a `record://<port>` pyserial handler (transports/protocol_record.py)
sits between python-OBD and the real port and notes every command with the lines the adapter answered,
up to its ">" prompt. So everything is caught the same way - python-OBD queries, the raw modes 02/06/0A,
manufacturer requests (services 21/22) and the AT SH commands that address them.

A recording is one JSON file:

    {"format": 1, "program": "OBDruid 0.8.0", "created": "2026-11-28T10:55:00", "port": "/dev/ttyUSB0",
     "exchanges": [{"t": 0.012, "cmd": "ATZ", "lines": ["ELM327 v2.3"]}, ...]}

Playback (`ReplayEmulator`) is the built-in simulator answering from such a file: for each request (and the
request address it was sent to) it plays the recorded answers in turn, in a loop, so live values keep
changing the way they did in the car. Requests the car was never asked get "NO DATA".
A recording holds whatever the car said, including its VIN - it stays on the user's computer unless they
share it.
"""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

from .simulator import FUNCTIONAL_ID, Elm327Emulator

FORMAT = 1
SUFFIX = ".json"
_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,120}\.json$")
_HEX_RE = re.compile(r"^[0-9A-F]+$")
# adapter questions answered from the recording when it has them (the rest of AT is handled by the emulator)
RECORDED_AT = ("RV", "DP", "DPN", "I", "@1")
SAVE_EVERY = 500          # exchanges between saves while recording, so a crash loses little
PROTOCOLS = {"1": "SAE J1850 PWM", "2": "SAE J1850 VPW", "3": "ISO 9141-2", "4": "ISO 14230-4 (KWP 5BAUD)",
             "5": "ISO 14230-4 (KWP FAST)", "6": "ISO 15765-4 (CAN 11/500)", "7": "ISO 15765-4 (CAN 29/500)",
             "8": "ISO 15765-4 (CAN 11/250)", "9": "ISO 15765-4 (CAN 29/250)", "A": "SAE J1939 (CAN 29/250)"}


class RecordingError(ValueError):
    """Missing, unreadable or invalid recording."""


# ---------------------------------------------------------------------------------------------- recording
class Recorder:
    """Collects command/answer pairs from the bytes going to and coming from the adapter."""

    def __init__(self, path: Path, port: str, program: str = ""):
        self.path = Path(path)
        self.port = port
        self.program = program
        self.created = datetime.now().isoformat(timespec="seconds")
        self.exchanges: list[dict] = []
        self._lock = threading.Lock()
        self._start = time.monotonic()
        self._out = bytearray()          # command being written
        self._in = bytearray()           # answer being read
        self._command: Optional[str] = None
        self._command_time = 0.0
        self._saved = 0

    def wrote(self, data: bytes) -> None:
        with self._lock:
            self._out.extend(data)
            while b"\r" in self._out:
                line, _, rest = bytes(self._out).partition(b"\r")
                self._out = bytearray(rest)
                self._command = line.decode("ascii", errors="replace")
                self._command_time = time.monotonic() - self._start
                self._in.clear()        # whatever came before belongs to no command

    def read(self, data: bytes) -> None:
        if not data:
            return
        with self._lock:
            self._in.extend(data)
            while b">" in self._in:
                answer, _, rest = bytes(self._in).partition(b">")
                self._in = bytearray(rest)
                self._finish(answer.decode("ascii", errors="replace"))
        if len(self.exchanges) - self._saved >= SAVE_EVERY:
            self.save()

    def _finish(self, answer: str) -> None:
        command, self._command = self._command, None
        if command is None:
            return
        lines = [line.strip() for line in re.split(r"[\r\n]+", answer)]
        lines = [line for line in lines if line]
        if lines and lines[0] == command.strip():      # echo, while ATE0 has not been sent yet
            lines = lines[1:]
        self.exchanges.append({"t": round(self._command_time, 3), "cmd": command, "lines": lines})

    def save(self) -> Path:
        with self._lock:
            data = {"format": FORMAT, "program": self.program, "created": self.created, "port": self.port,
                    "exchanges": list(self.exchanges)}
            self._saved = len(self.exchanges)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
        tmp.replace(self.path)
        return self.path


_armed: dict[str, Recorder] = {}
_armed_lock = threading.Lock()


def arm(port: str, directory: Path, program: str = "") -> tuple[str, Recorder]:
    """Prepare recording of the next opening of `port`; returns the URL to open instead and the recorder."""
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    path = Path(directory) / f"{stamp}{SUFFIX}"
    n = 2
    while path.exists():
        path = Path(directory) / f"{stamp}-{n}{SUFFIX}"
        n += 1
    recorder = Recorder(path, port, program)
    with _armed_lock:
        _armed[port] = recorder
    return "record://" + port, recorder


def take_armed(port: str) -> Recorder:
    """The recorder waiting for `port` (used by the record:// handler)."""
    with _armed_lock:
        recorder = _armed.pop(port, None)
    if recorder is None:
        raise RecordingError(f"No recording prepared for {port}")
    return recorder


# ---------------------------------------------------------------------------------------------- playback
def normalize(command: str) -> str:
    return command.strip().replace(" ", "").upper()


@dataclass
class Recording:
    path: Path
    created: str = ""
    program: str = ""
    port: str = ""
    duration: float = 0.0
    exchanges: int = 0
    # (request address, request) -> recorded answers, in order
    answers: dict[tuple[str, str], list[list[str]]] = field(default_factory=dict)
    # AT / ST questions -> recorded answers
    adapter: dict[str, list[list[str]]] = field(default_factory=dict)

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def protocol(self) -> str:
        """Protocol name as the adapter gave it (ATDP), or from its number (ATDPN, what python-OBD asks)."""
        for command in ("ATDP", "ATDPN"):
            for lines in self.adapter.get(command, []):
                if lines:
                    text = lines[0].replace("AUTO, ", "")
                    return PROTOCOLS.get(text.lstrip("A"), text) if command == "ATDPN" else text
        return ""

    @property
    def requests(self) -> int:
        return len(self.answers)

    def summary(self) -> dict:
        return {"name": self.name, "created": self.created, "program": self.program, "port": self.port,
                "protocol": self.protocol.replace("AUTO, ", ""), "duration": round(self.duration, 1),
                "exchanges": self.exchanges, "requests": self.requests, "size": self.path.stat().st_size}


def load(path: Path) -> Recording:
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise RecordingError(f"Cannot read recording {path.name}: {e}") from e
    if not isinstance(data, dict) or data.get("format") != FORMAT or not isinstance(data.get("exchanges"), list):
        raise RecordingError(f"{path.name} is not an OBDruid recording")
    rec = Recording(path, created=str(data.get("created") or ""), program=str(data.get("program") or ""),
                    port=str(data.get("port") or ""))
    header, last = FUNCTIONAL_ID, ""
    for item in data["exchanges"]:
        if not isinstance(item, dict) or not isinstance(item.get("lines"), list):
            continue
        command = normalize(str(item.get("cmd", "")))
        if command == "":
            command = last           # a bare carriage return repeats the previous command
        last = command
        if not command or not command.isprintable():
            continue                 # baud rate detection noise
        lines = [str(line) for line in item["lines"] if str(line) != "SEARCHING..."]
        rec.exchanges += 1
        rec.duration = max(rec.duration, float(item.get("t") or 0))
        if command in ("ATZ", "ATD", "ATWS"):
            header = FUNCTIONAL_ID
        elif command.startswith("ATSH"):
            header = command[4:]
        elif command.startswith(("AT", "ST")):
            rec.adapter.setdefault(command, []).append(lines)
        elif _HEX_RE.match(command):
            if len(command) % 2 == 1 and len(command) > 2:
                command = command[:-1]   # python-OBD "fast" mode appends the expected frame count
            rec.answers.setdefault((header, command), []).append(lines)
    if not rec.answers:
        raise RecordingError(f"{path.name} holds no answers from a car")
    return rec


def list_recordings(directory: Path) -> list[dict]:
    """Recordings in `directory`, newest first; unreadable files are listed with an error."""
    out = []
    directory = Path(directory)
    if not directory.is_dir():
        return out
    for path in sorted(directory.glob("*" + SUFFIX), reverse=True):
        try:
            out.append(load(path).summary())
        except RecordingError as e:
            out.append({"name": path.name, "error": str(e), "size": path.stat().st_size})
    return out


def find(directory: Path, name: str) -> Path:
    """Path of a recording by its file name, refusing anything that could leave `directory`."""
    if not _NAME_RE.match(name or "") or name.startswith("."):
        raise RecordingError(f"Bad recording name: {name!r}")
    path = Path(directory) / name
    if not path.is_file():
        raise RecordingError(f"No such recording: {name}")
    return path


class ReplayEmulator(Elm327Emulator):
    """The ELM327 emulator answering from a recording instead of its engine model."""

    def __init__(self, recording: Recording, transport: str | None = None):
        super().__init__(stored_dtcs=(), pending_dtcs=(), vin=None, transport=transport)
        self.recording = recording
        self._turn: dict = {}

    def _next(self, table: dict, key) -> list[str] | None:
        answers = table.get(key)
        if not answers:
            return None
        turn = self._turn.get(key, 0)
        self._turn[key] = turn + 1
        return list(answers[turn % len(answers)])

    def _respond(self, cmd: str) -> list[str]:
        if cmd.startswith("ST"):
            return self._next(self.recording.adapter, cmd) or ["?"]
        return super()._respond(cmd)

    def _at(self, arg: str) -> list[str]:
        if arg in RECORDED_AT:
            found = self._next(self.recording.adapter, "AT" + arg)
            if found is not None:
                return found
        return super()._at(arg)

    def _obd(self, cmd: str) -> list[str]:
        found = self._next(self.recording.answers, (self.header, cmd))
        return found if found is not None else ["NO DATA"]
