"""Pure Mac 1.1.13 body contract reused from the reviewed prior publisher.
No network, environment lookup or mutation path.
Original publisher SHA256: 79fc7f27729f014b5e8988e66ee494339ffa495db71cbb013fca530bfdf28870
"""

import base64
import hashlib
import json
import re

VERSION = "1.1.13"
ASSET_NAMES = {f"RUFUS-Race-Manager-{VERSION}-{arch}.dmg{suffix}" for arch in ("arm64", "x64") for suffix in ("", ".blockmap")} | {"latest-mac.yml", f"RELEASE-NOTES-{VERSION}-MAC-EN.md", f"RELEASE-SOURCES-{VERSION}-MAC.json", "SHA256SUMS-MAC.txt"}

def sha(body):
    return hashlib.sha256(body).hexdigest()

def require(condition, reason):
    if not condition:
        raise Rejected(reason)

class Rejected(Exception):
    pass

def asset_map(assets):
    result = {a["name"]: a for a in assets}
    require(len(result) == len(assets), "DUPLICATE_ASSET_NAMES")
    return result

def asset_content_type(name):
    if name.endswith(".dmg"):
        return "application/x-apple-diskimage"
    if name.endswith(".json"):
        return "application/json"
    if name.endswith(".blockmap"):
        return "application/octet-stream"
    return "text/plain; charset=utf-8"

def validate_bodies(bodies, plan):
    require(set(bodies) == ASSET_NAMES, "BODY_SET")
    assets = asset_map(plan["macAssets"])
    for name, body in bodies.items():
        require(len(body) == assets[name]["bytes"] and sha(body) == assets[name]["sha256"], "SOURCE_BODY_MISMATCH")
    manifest = json.loads(bodies[f"RELEASE-SOURCES-{VERSION}-MAC.json"])
    require(manifest["version"] == VERSION and manifest["environment"] == "production", "MANIFEST_SCOPE")
    require(manifest["buildSources"] == plan["sourcePins"] and manifest["macQaAccepted"] is True, "MANIFEST_SOURCE_OR_QA")
    packages = manifest["packageChecks"]
    require(len(packages) == 2 and {p["architecture"] for p in packages} == {"arm64", "x64"}, "BOTH_ARCHITECTURES")
    for p in packages:
        require(p["sourceCommit"] == plan["sourcePins"]["electron"] and p["environment"] == "production" and p["version"] == VERSION, "PACKAGE_SOURCE")
        require(p["signedNotarizedStapledGatekeeper"] is True and p["completeBackendStartup"] is True and p["nativePendingBodyReopenWithoutNetwork"] is True, "PACKAGE_CHECKS")
    binaries = {name for name in ASSET_NAMES if name.endswith((".dmg", ".blockmap"))}
    manifest_assets = asset_map(manifest["artifacts"])
    require(set(manifest_assets) == binaries and all(manifest_assets[name] == assets[name] for name in binaries), "MANIFEST_BINARY_MISMATCH")
    sums = bodies["SHA256SUMS-MAC.txt"].decode().splitlines()
    expected = {name: a["sha256"] for name, a in assets.items() if name != "SHA256SUMS-MAC.txt"}
    require(len(sums) == 7 and dict((line[66:], line[:64]) for line in sums if line[64:66] == "  ") == expected, "CHECKSUM_SET")
    metadata = bodies["latest-mac.yml"].decode()
    require(metadata.startswith("version: 1.1.13\n"), "FEED_VERSION")
    expected_feed = "version: 1.1.13\nfiles:\n"
    for arch in ("arm64", "x64"):
        name = f"RUFUS-Race-Manager-{VERSION}-{arch}.dmg"
        digest = base64.b64encode(hashlib.sha512(bodies[name]).digest()).decode()
        require(f"  - url: {name}\n    sha512: {digest}\n    size: {len(bodies[name])}\n" in metadata, "FEED_DIGEST")
        expected_feed += f"  - url: {name}\n    sha512: {digest}\n    size: {len(bodies[name])}\n"
    date = re.search(r"^releaseDate: '([0-9T:Z.\-]+)'$", metadata, re.M)
    require(date is not None, "FEED_DATE")
    expected_feed += f"path: {name}\nsha512: {digest}\nreleaseDate: '{date[1]}'\n"
    require(metadata == expected_feed, "EXACT_MAC_FEED_REQUIRED")
    require(bodies[f"RELEASE-NOTES-{VERSION}-MAC-EN.md"].decode() == plan["releaseNotes"], "NOTES_BODY")
