#!/usr/bin/env python3
"""Fail when a pinned Service address and the literals that use it disagree.

Every address in the Service range that is written as a literal under
`kustomization/` must be the `clusterIP` of a Service, and no two Services
may share one.  Pins come from `kustomize build --enable-helm` of every
overlay.  Literals come from the raw text of every file under
`kustomization/`, except the gitignored expanded `charts` directories.  A
literal that is changed to a different pinned address still passes.
`EXEMPT` lists the addresses that no Service pins.
"""

import ipaddress
import re
import subprocess
import sys
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml

ROOT: Path = Path("kustomization")
OVERLAYS: Path = ROOT / "overlays"
CIDR_SOURCE: Path = Path("plays/kairos/templates/config.yml.j2")

EXEMPT: dict[ipaddress.IPv4Address, str] = {
    ipaddress.IPv4Address("172.17.251.13"): "forgejo-runner-dns has no pinned clusterIP.",
}

LITERAL = re.compile(r"(?<![\d.])(?P<address>\d{1,3}(?:\.\d{1,3}){3})(?:/(?P<prefix>\d{1,2}))?(?![\d.]*\d)")
EXPANDED_CHARTS = "charts"

Object = dict[str, Any]
Identity = tuple[str, str]


class Loader(yaml.SafeLoader):
    pass


# Some CRD schemas hold a bare `=` in an enum.  YAML 1.1 reads it as the
# "value" tag, and `SafeLoader` has no constructor for that tag.
def construct_value(loader: Loader, node: yaml.ScalarNode) -> str:
    return str(loader.construct_scalar(node))


Loader.add_constructor("tag:yaml.org,2002:value", construct_value)


def render(overlay: Path) -> list[Object]:
    result = subprocess.run(
        ["kustomize", "build", "--enable-helm", str(overlay)],
        capture_output=True,
        check=False,
        text=True,
    )
    if result.returncode != 0:
        sys.exit(f"kustomize build failed for {overlay}:\n{result.stderr}")
    return [document for document in yaml.load_all(result.stdout, Loader=Loader) if document]


def service_cidr() -> ipaddress.IPv4Network:
    match = re.search(r"--service-cidr=([\d./]+)", CIDR_SOURCE.read_text())
    if match is None:
        sys.exit(f"{CIDR_SOURCE} has no `--service-cidr`.  Point CIDR_SOURCE at the file that sets it.")
    return ipaddress.IPv4Network(match.group(1))


def rendered_pins() -> dict[Identity, tuple[ipaddress.IPv4Address, list[str]]]:
    pins: dict[Identity, tuple[ipaddress.IPv4Address, list[str]]] = {}
    for overlay in sorted(OVERLAYS.glob("*/*")):
        for obj in render(overlay):
            if obj.get("kind") != "Service":
                continue
            value = (obj.get("spec") or {}).get("clusterIP")
            try:
                address = ipaddress.IPv4Address(value)
            except ValueError:
                continue
            metadata = obj["metadata"]
            identity = (metadata.get("namespace", "default"), metadata["name"])
            pins.setdefault(identity, (address, []))[1].append(overlay.name)
    return pins


def literals(cidr: ipaddress.IPv4Network) -> Iterator[tuple[ipaddress.IPv4Address, str]]:
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file() or EXPANDED_CHARTS in path.relative_to(ROOT).parts:
            continue
        text = path.read_text(errors="replace")
        for number, line in enumerate(text.splitlines(), start=1):
            for match in LITERAL.finditer(line):
                try:
                    address = ipaddress.IPv4Address(match["address"])
                except ValueError:
                    continue
                if address in cidr and not is_range(match["address"], match["prefix"]):
                    yield address, f"{path}:{number}"


def is_range(address: str, prefix: str | None) -> bool:
    if prefix is None or int(prefix) == 32:
        return False
    try:
        ipaddress.IPv4Network(f"{address}/{prefix}", strict=True)
    except ValueError:
        return False
    return True


def main() -> int:
    cidr = service_cidr()
    exempt = {next(cidr.hosts()): "k3s assigns the API server this address."} | EXEMPT
    pins = rendered_pins()

    holders: dict[ipaddress.IPv4Address, list[Identity]] = defaultdict(list)
    for identity, (address, _) in pins.items():
        holders[address].append(identity)

    problems = []
    for address, identities in sorted(holders.items()):
        if len(identities) > 1:
            problems.append(f"{address} is pinned by {len(identities)} Services:")
            for namespace, name in sorted(identities):
                overlays = ", ".join(sorted(set(pins[(namespace, name)][1])))
                problems.append(f"  {namespace}/{name} (overlays: {overlays})")
            problems.append("  Give each of these a different free address in the Service range.")
        if address in exempt:
            names = ", ".join(f"{namespace}/{name}" for namespace, name in sorted(identities))
            problems.append(f"{address} is exempt ({exempt[address]}) but {names} pins it.  Remove it from EXEMPT.")

    uses = list(literals(cidr))
    for address, where in uses:
        if address not in holders and address not in exempt:
            problems.append(
                f"{where}: {address} is in {cidr} and no Service pins it.  "
                "Change it to the `clusterIP` of the Service it names, or pin it with `clusterIP` on that Service."
            )
    used = {address for address, _ in uses}
    problems.extend(
        f"{address} is exempt ({why}) but no literal uses it.  Remove it from the exemptions."
        for address, why in sorted(exempt.items())
        if address not in used
    )

    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1
    exempt_count = sum(address in exempt for address, _ in uses)
    print(f"{len(uses)} literals in {cidr} match {len(holders)} pinned addresses ({exempt_count} exempt).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
