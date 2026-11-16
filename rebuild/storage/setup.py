"""Create external, owner-readable qualification credentials without overwriting them."""
import json
import os
from pathlib import Path
import secrets
import sys

BUCKETS = {"public": "b31-official-synthetic", "owner-a": "b31-private-owner-a",
           "owner-b": "b31-private-owner-b"}


def initialize(directory):
    """Create a fresh private directory and separate server/client identity files."""
    directory = Path(directory).resolve()
    if directory.exists():
        raise ValueError("credential directory already exists")
    directory.mkdir(mode=0o700, parents=True)
    (directory / "clients").mkdir(mode=0o700)
    identities = []
    for name in ["bootstrap", *BUCKETS]:
        credentials = {"accessKey": secrets.token_hex(12), "secretKey": secrets.token_hex(32)}
        actions = ["Admin"] if name == "bootstrap" else [
            f"{action}:{BUCKETS[name]}" for action in ["Read", "Write", "List"]]
        identities.append({"name": name, "credentials": [credentials], "actions": actions})
        target = directory / ("bootstrap.json" if name == "bootstrap" else f"clients/{name}.json")
        target.write_text(json.dumps(credentials))
        target.chmod(0o600)
    # Bucket creator metadata must outlive its temporary login credential.
    accounts = [{"id": "bootstrap", "displayName": "B3.1 bucket creator"}]
    (directory / "s3.json").write_text(json.dumps({"identities": identities, "accounts": accounts}))
    (directory / "runtime.env").write_text(
        f"STORAGE_UID={os.getuid()}\nSTORAGE_GID={os.getgid()}\nSTORAGE_SECRETS={directory}\n")
    for name in ["s3.json", "runtime.env"]:
        (directory / name).chmod(0o600)


def seal(directory):
    """Remove the bootstrap identity from the server configuration after bucket creation."""
    path = Path(directory) / "s3.json"
    config = json.loads(path.read_text())
    config["identities"] = [i for i in config["identities"] if i["name"] != "bootstrap"]
    path.write_text(json.dumps(config))


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in {"init", "seal"}:
        raise SystemExit("usage: setup.py init|seal EXTERNAL_DIRECTORY")
    (initialize if sys.argv[1] == "init" else seal)(sys.argv[2])
