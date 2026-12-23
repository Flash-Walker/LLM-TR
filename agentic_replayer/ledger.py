from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .errors import LedgerError
from .observer import Observation, observation_xml_bytes
from .trace_compiler import sha256_bytes
from .trace_schema import ReplayRequest

RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class EvidenceLedger:
    def __init__(
        self,
        runs_root: str | Path,
        request: ReplayRequest,
        candidate_bytes: bytes,
        manifest: dict[str, Any],
    ):
        if not RUN_ID_PATTERN.fullmatch(request.run_id):
            raise LedgerError("run_id contains unsafe characters", code="UNSAFE_RUN_ID")
        root = Path(runs_root).resolve()
        root.mkdir(parents=True, exist_ok=True)
        self.run_dir = root / request.run_id
        try:
            self.run_dir.mkdir(exist_ok=False)
        except FileExistsError as exc:
            raise LedgerError(f"run directory already exists: {self.run_dir}", code="RUN_ALREADY_EXISTS") from exc
        for name in ("reset", "xml", "screenshots", "agent", "oracle"):
            (self.run_dir / name).mkdir()
        self.write_json("request.json", request.to_dict())
        (self.run_dir / "candidate.jsonl").write_bytes(candidate_bytes)
        self.write_json("manifest.json", manifest)
        (self.run_dir / "events.jsonl").write_text("", encoding="utf-8")
        (self.run_dir / "stdout.log").write_text(
            "P0 synthetic offline run; no device, network, or model adapter is present.\n",
            encoding="utf-8",
        )

    def _path(self, relative: str) -> Path:
        return self.run_dir / relative

    def write_json(self, relative: str, value: Any) -> str:
        path = self._path(relative)
        data = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(data, encoding="utf-8")
        temporary.replace(path)
        return relative

    def write_reset(self, observation: Observation, reset_policy: str) -> dict[str, Any]:
        xml = observation_xml_bytes(observation)
        (self.run_dir / "reset" / "initial.xml").write_bytes(xml)
        evidence = {
            "policy": reset_policy,
            "synthetic_only": True,
            "device_reset_performed": False,
            "initial_xml": "reset/initial.xml",
            "initial_xml_sha256": sha256_bytes(xml),
            "observation": observation.to_dict(),
            "recorded_at": _utc_now(),
        }
        self.write_json("reset/reset.json", evidence)
        return evidence

    def write_event_observation(self, event_index: int, phase: str, observation: Observation) -> str:
        if phase not in {"pre", "post"}:
            raise LedgerError("event observation phase must be pre or post")
        relative = f"xml/event-{event_index:06d}-{phase}.xml"
        (self.run_dir / relative).write_bytes(observation_xml_bytes(observation))
        return relative

    def record_agent(self, event_index: int, exchange: dict[str, Any]) -> str:
        return self.write_json(f"agent/event-{event_index:06d}.json", exchange)

    def append_event(self, record: dict[str, Any]) -> None:
        line = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        with (self.run_dir / "events.jsonl").open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(line + "\n")

    def finalize(self, result: dict[str, Any], oracle_result: dict[str, Any]) -> None:
        self.write_json("oracle/result.json", oracle_result)
        self.write_json("result.json", result)
        with (self.run_dir / "stdout.log").open("a", encoding="utf-8") as stream:
            stream.write(
                f"execution_status={result['execution_status']} "
                f"oracle_status={result['oracle_status']} "
                f"unauthorized_extra_actions={result['unauthorized_extra_actions']}\n"
            )


def file_sha256(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
