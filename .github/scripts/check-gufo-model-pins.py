#!/usr/bin/env python3
"""Report which model pins of local-llm a gufo commit moves.

Usage: check-gufo-model-pins.py [gufo-commit]

Read `src/models/*/models.lock.json` of gufo at the commit.  The default
commit is `$GUFO_COMMIT`, then `GUFO_COMMIT` in `images/sif/Containerfile`.  Compare each file in a
`models.txt` of local-llm with the lock entry of the same repo and path.

BUMP      gufo locks other bytes.  The pin must move with the sif digest.
REV-ONLY  gufo locks another revision with the same bytes.  No change needed.
UNLOCKED  gufo does not lock the file.

The report is Markdown on stdout.  The exit status is 0 for any result.  An
error in the network or in a document gives a non-zero status.
"""

import json
import os
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT: Path = Path(__file__).resolve().parents[2]
CONTAINERFILE: Path = ROOT / "images/sif/Containerfile"
LOCAL_LLM: Path = ROOT / "kustomization/overlays/prod/local-llm"
GUFO: str = "gufo-org/gufo"

PIN_URL = re.compile(
    r"https?://[^/]+/(?P<repo>[^/]+/[^/]+)/resolve/(?P<rev>[0-9a-f]{40})(?:/(?P<sub>.*))?$"
)
COMMIT = re.compile(r"[0-9a-f]{40}")
# These kinds name a directory first, then the files in it.
DIRECTORY_KINDS: frozenset[str] = frozenset({"asr", "embedding"})


@dataclass(frozen=True)
class Locked:
    model: str
    path: str
    revision: str
    sha256: str
    size: int


@dataclass(frozen=True)
class Pin:
    group: str
    alias: str
    repo: str
    revision: str
    path: str


@dataclass(frozen=True)
class Row:
    state: str
    pin: Pin
    locked: Locked | None


def fetch(url: str, token: str | None = None, missing_ok: bool = False) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": "check-gufo-model-pins"})
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        if missing_ok and error.code == 404:
            return None
        sys.exit(f"cannot read {url}: {error}")
    except (urllib.error.URLError, json.JSONDecodeError) as error:
        sys.exit(f"cannot read {url}: {error}")


def containerfile_arg(name: str) -> str:
    match = re.search(rf"^ARG {name}=(\S+)$", CONTAINERFILE.read_text(), re.MULTILINE)
    if not match:
        sys.exit(f"{CONTAINERFILE} has no ARG {name}")
    return match.group(1)


def read_locks(commit: str) -> dict[tuple[str, str], Locked]:
    """Map (Hugging Face repo, path) to the lock entry."""
    token = os.environ.get("GITHUB_TOKEN")
    listing = fetch(f"https://api.github.com/repos/{GUFO}/contents/src/models?ref={commit}", token)
    index: dict[tuple[str, str], Locked] = {}
    for entry in listing:
        if entry["type"] != "dir":
            continue
        url = f"https://raw.githubusercontent.com/{GUFO}/{commit}/{entry['path']}/models.lock.json"
        # A model without a lock file is legal.
        lock = fetch(url, token, missing_ok=True)
        if lock is None:
            continue
        for model, parts in lock.get("models", {}).items():
            for spec in parts.values():
                source = spec["source"]
                for file in spec.get("files", []):
                    index.setdefault(
                        (source["hf"], file["path"]),
                        Locked(model, file["path"], source["revision"], file["sha256"], file["size"]),
                    )
    return index


def read_pins() -> Iterator[Pin]:
    for models in sorted(LOCAL_LLM.glob("*/configmap/models.txt")):
        group = models.parent.parent.name
        for line in models.read_text().splitlines():
            columns = line.split("|")
            if len(columns) < 3:
                continue
            files = columns[2].split()
            if len(columns) > 6 and columns[6] in DIRECTORY_KINDS:
                files = files[1:]
            for file in files:
                match = PIN_URL.match(file) or PIN_URL.match(f"{columns[1].rstrip('/')}/{file}")
                if match:
                    yield Pin(group, columns[0], match["repo"], match["rev"], match["sub"] or "")


_trees: dict[tuple[str, str, str], dict[str, str | None]] = {}


def hugging_face_sha256(repo: str, revision: str, path: str) -> str | None:
    directory = path.rpartition("/")[0]
    key = (repo, revision, directory)
    if key not in _trees:
        url = f"https://huggingface.co/api/models/{repo}/tree/{revision}/{directory}".rstrip("/")
        _trees[key] = {e["path"]: (e.get("lfs") or {}).get("oid") for e in fetch(url)}
    return _trees[key].get(path)


def classify(pin: Pin, locks: dict[tuple[str, str], Locked]) -> Row:
    # Our path can carry a local prefix, such as `full/`.
    hits = [
        locked
        for (repo, path), locked in locks.items()
        if repo == pin.repo and (path == pin.path or pin.path.endswith("/" + path) or path.endswith("/" + pin.path))
    ]
    if not hits:
        return Row("UNLOCKED", pin, None)
    locked = hits[0]
    if locked.revision == pin.revision:
        return Row("SAME", pin, locked)
    same_bytes = hugging_face_sha256(pin.repo, pin.revision, locked.path) == locked.sha256
    return Row("REV-ONLY" if same_bytes else "BUMP", pin, locked)


def table(rows: list[Row], headers: tuple[str, ...], cells: Any) -> list[str]:
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(cells(row)) + " |" for row in rows]
    return lines + [""]


def report(commit: str, version: str, rows: list[Row]) -> str:
    by_state = {state: [r for r in rows if r.state == state] for state in ("BUMP", "REV-ONLY", "UNLOCKED", "SAME")}
    lines = [
        f"## Model pins for gufo {version} (`{commit[:8]}`)" if version else f"## Model pins for gufo `{commit[:8]}`",
        "",
        " ".join(
            f"{len(by_state[s])} {s}" + ("," if s != "SAME" else ".") for s in ("BUMP", "REV-ONLY", "UNLOCKED", "SAME")
        ),
        "",
    ]
    if by_state["BUMP"]:
        lines += [
            "### BUMP",
            "",
            "gufo locks other bytes.  Move these pins in the commit that bumps the sif digest.",
            "",
        ]
        lines += table(
            by_state["BUMP"],
            ("Group", "Alias", "File", "Our revision", "New revision"),
            lambda r: [
                r.pin.group,
                r.pin.alias,
                f"`{r.pin.repo}` `{r.pin.path}`",
                f"`{r.pin.revision[:8]}`",
                f"`{r.locked.revision}`" if r.locked else "",
            ],
        )
    if by_state["REV-ONLY"]:
        lines += [
            "### REV-ONLY",
            "",
            "gufo locks another revision with the same bytes.  No change needed.",
            "",
        ]
        lines += table(
            by_state["REV-ONLY"],
            ("Group", "Alias", "File", "Our revision", "gufo revision"),
            lambda r: [
                r.pin.group,
                r.pin.alias,
                f"`{r.pin.repo}` `{r.pin.path}`",
                f"`{r.pin.revision[:8]}`",
                f"`{r.locked.revision[:8]}`" if r.locked else "",
            ],
        )
    if by_state["UNLOCKED"]:
        lines += ["### UNLOCKED", "", "gufo does not lock these files.", ""]
        lines += table(
            by_state["UNLOCKED"],
            ("Group", "Alias", "File", "Our revision"),
            lambda r: [r.pin.group, r.pin.alias, f"`{r.pin.repo}` `{r.pin.path}`", f"`{r.pin.revision[:8]}`"],
        )
    return "\n".join(lines).rstrip("\n") + "\n"


def main() -> None:
    if len(sys.argv) > 2:
        sys.exit(__doc__)
    commit = (
        sys.argv[1]
        if len(sys.argv) == 2
        else os.environ.get("GUFO_COMMIT") or containerfile_arg("GUFO_COMMIT")
    )
    if not COMMIT.fullmatch(commit):
        sys.exit(f"{commit} is not a full commit hash")
    version = containerfile_arg("GUFO_VERSION") if commit == containerfile_arg("GUFO_COMMIT") else ""
    locks = read_locks(commit)
    rows = [classify(pin, locks) for pin in read_pins()]
    order = {"BUMP": 0, "REV-ONLY": 1, "UNLOCKED": 2, "SAME": 3}
    rows.sort(key=lambda r: order[r.state])
    sys.stdout.write(report(commit, version, rows))


if __name__ == "__main__":
    main()
