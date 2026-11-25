"""Publish the public coverage export atomically from the live discovery runtime."""

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
from tempfile import NamedTemporaryFile


def publish(destination, raw, expected_scopes):
    """Replace the public file only after every expected scope appears exactly once."""
    value = json.loads(raw)
    timestamp = datetime.fromisoformat(value["as_of"])
    if set(value) != {"as_of", "rows"} or timestamp.utcoffset() is None:
        raise ValueError("Malformed public snapshot")
    rows = value["rows"]
    if not expected_scopes or [row[0] for row in rows] != expected_scopes:
        raise ValueError("Coverage scope inventory differs from the deployed inventory")
    for row in rows:
        if (len(row) != 4 or not all(isinstance(item, str) for item in row)
                or not row[1] or row[3] not in {"missing", "registered", "enrolled", "checked"}):
            raise ValueError("Invalid public coverage fields")
    if destination.exists():
        previous = json.loads(destination.read_bytes())
        if timestamp < datetime.fromisoformat(previous["as_of"]):
            raise ValueError("Older public snapshot")
    with NamedTemporaryFile(dir=destination.parent, delete=False) as pending:
        try:
            pending.write(raw)
            pending.flush()
            os.fchmod(pending.fileno(), 0o644)
            os.fsync(pending.fileno())
            os.replace(pending.name, destination)
        finally:
            Path(pending.name).unlink(missing_ok=True)


def main():
    """Read the existing database in its owning container and publish only the public export."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", required=True)
    parser.add_argument("--inventory", type=Path, required=True, help="Ordered list of applicable public scope IDs")
    parser.add_argument("--destination", type=Path, required=True)
    args = parser.parse_args()
    exporter = Path(__file__).with_name("export_public_coverage.py")
    raw = subprocess.run(["docker", "exec", "-i", args.runtime, "python", "-B", "-"],
                         input=exporter.read_bytes(), stdout=subprocess.PIPE, check=True, timeout=90).stdout
    publish(args.destination, raw, json.loads(args.inventory.read_bytes()))


if __name__ == "__main__":
    main()
