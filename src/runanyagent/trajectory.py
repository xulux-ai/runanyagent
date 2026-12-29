import json
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile

from atif.adapters import ConvertOptions, convert_stream
from atif.findings import Severity
from atif.validation import validate_bytes


def convert(data: bytes, source: str, target: str, model=None) -> bytes:
    out = BytesIO()
    result = convert_stream(
        BytesIO(data),
        out,
        from_format=source,
        to_format=target,
        options=ConvertOptions(model=model),
        self_contained=True,
    )
    payload = out.getvalue()
    for finding in (*result.findings, *validate_bytes(payload)):
        if finding.severity == Severity.ERROR:
            raise ValueError(f"ATIF {finding.rule_id}: {finding.message}")
    if not payload:
        raise ValueError("Empty ATIF output")
    return payload


@dataclass(frozen=True)
class Trajectory:
    data: bytes

    @classmethod
    def from_log(cls, data: bytes, agent: str, model: str | None = None):
        # ATIF's JSONL reader splits on Unicode line boundaries, even in
        # quoted strings. Escape those characters without changing their values.
        for char in ("\x85", "\u2028", "\u2029"):
            data = data.replace(char.encode(), json.dumps(char)[1:-1].encode())
        payload = convert(data, agent, "atif@2.0", model)
        if not any(json.loads(line)["type"] == "step" for line in payload.splitlines()):
            raise ValueError("No trajectory steps found in session")
        return cls(payload)

    def save(self, path: str | Path):
        dest = Path(path)
        data = (
            convert(self.data, "atif@2.0", "atif@1")
            if dest.suffix == ".json"
            else self.data
        )
        dest.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=dest.parent, delete=False) as file:
            try:
                file.write(data)
                file.close()
                Path(file.name).replace(dest)
            finally:
                Path(file.name).unlink(missing_ok=True)
