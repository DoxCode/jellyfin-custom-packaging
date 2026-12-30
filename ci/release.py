"""Gate versioned GHCR uploads and promote only a verified digest."""
import base64
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from smoke import docker, smoke
from sources import proof_name

IMAGE = "ghcr.io/doxcode/jellyfin-custom"
ROOT = "https://ghcr.io/v2/" + IMAGE.removeprefix("ghcr.io/") + "/"
TAG = re.compile(r"12\.4-custom\.([1-9][0-9]*)\.([1-9][0-9]*)")
REPO = "repos/DoxCode/jellyfin-custom-packaging"


def api(path):
    req = Request("https://api.github.com/" + path,
                  headers={"Authorization": "Bearer " + os.environ["GH_TOKEN"]})
    with urlopen(req, timeout=30) as response:
        return json.load(response)


def summary(message):
    print(message)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as output:
        print(message, file=output)


def check_test(sources):
    if not all(re.fullmatch(r"[0-9a-f]{40}", sources.get(key) or "") for key in ("packaging", "web", "server")):
        raise SystemExit("Missing or invalid source revisions")
    path = REPO + "/actions/workflows/publish-docker.yml/runs"
    runs = api(f"{path}?branch=master&event=workflow_dispatch&status=success"
               f"&head_sha={sources['packaging']}&per_page=30")
    for run in runs["workflow_runs"]:
        expected = f"{proof_name(sources)}-{run['run_attempt']}"
        artifacts = api(f"{REPO}/actions/runs/{run['id']}/artifacts")
        if any(a["name"] == expected and not a["expired"] for a in artifacts["artifacts"]):
            summary(f"Prueba previa con los mismos commits [#{run['id']}]({run['html_url']})")
            return
    raise SystemExit("Run a successful test on these three commits before publishing")


def registry_headers():
    path = IMAGE.removeprefix("ghcr.io/")
    auth = f"{os.environ['GITHUB_ACTOR']}:{os.environ['GH_TOKEN']}"
    token_url = f"https://ghcr.io/token?service=ghcr.io&scope=repository:{path}:pull,push"
    token_req = Request(token_url, headers={"Authorization": "Basic " + base64.b64encode(auth.encode()).decode()})
    with urlopen(token_req, timeout=30) as response:
        token = json.load(response)["token"]
    return {"Authorization": f"Bearer {token}",
            "Accept": "application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json"}


def registry(first=False):
    # Read the tags and their actual manifest digests from the OCI registry.
    headers = registry_headers()
    names = set()
    url = ROOT + "tags/list?n=100"
    while True:
        try:
            response = urlopen(Request(url, headers=headers), timeout=30)
        except HTTPError as error:
            if first and error.code == 404 and not names:
                return {}
            raise
        with response:
            page = json.load(response).get("tags") or []
            if not page or not response.headers.get("Link"):
                names.update(page)
                break
            if page[-1] in names:
                raise SystemExit("Unexpected registry pagination")
            names.update(page)
            url = ROOT + "tags/list?n=100&last=" + quote(page[-1], safe="")

    tags = dict.fromkeys(names)
    versions = sorted((tag for tag in names if TAG.fullmatch(tag)), key=number, reverse=True)
    # Only the current release and the previous stable digest are needed.
    for tag in (["stable"] if "stable" in names else []) + versions:
        req = Request(ROOT + "manifests/" + tag, method="HEAD", headers=headers)
        with urlopen(req, timeout=30) as response:
            tags[tag] = response.headers["Docker-Content-Digest"]
            if not tags[tag]:
                raise SystemExit("Missing manifest digest")
        if tag != "stable" and ("stable" not in names or tags[tag] == tags["stable"]):
            break
    return tags


def image_sources(info):
    labels = info["Config"]["Labels"]
    if labels.get("org.opencontainers.image.source") != "https://github.com/DoxCode/jellyfin-custom-packaging":
        raise SystemExit("Unexpected image source")
    return {
        "packaging": labels.get("org.opencontainers.image.revision"),
        "web": labels.get("io.doxcode.jellyfin-web.revision"),
        "server": labels.get("io.doxcode.jellyfin-server.revision"),
    }


def number(version):
    parsed = TAG.fullmatch(version)
    if not parsed or len(version) > 128:
        raise SystemExit("Invalid version")
    return tuple(map(int, parsed.groups()))


def check_order(version, tags, promoting=False):
    target = number(version)
    if not promoting and version in tags:
        raise SystemExit("Version already published")
    if any(number(tag) > target for tag in tags if TAG.fullmatch(tag)):
        raise SystemExit("Newer version already published")
    if "stable" in tags and not any(TAG.fullmatch(tag) and digest == tags["stable"]
                                    for tag, digest in tags.items()):
        raise SystemExit("Cannot identify the version behind stable")


def login():
    subprocess.run(["docker", "login", "ghcr.io", "-u", os.environ["GITHUB_ACTOR"], "--password-stdin"],
                   input=os.environ["GH_TOKEN"], text=True, check=True)


def push(tag, image_id):
    ref = f"{IMAGE}:{tag}"
    docker("tag", image_id, ref)
    result = subprocess.check_output(["docker", "push", ref], text=True, timeout=1200)
    match = re.search(r"digest: (sha256:[0-9a-f]{64})", result)
    if not match:
        raise SystemExit("No registry digest in Docker output")
    digest = match.group(1)
    summary(f"- `{ref}` → `{digest}`")
    return digest


def wait_for_tag(tag, digest):
    for _ in range(12):
        try:
            tags = registry()
            if tags.get(tag) == digest:
                return tags
        except HTTPError as error:
            if error.code != 404:
                raise
        time.sleep(5)
    raise SystemExit(f"Could not verify digest for tag {tag}")


def promote(version, digest):
    # Reuse the exact manifest bytes instead of exporting the image again.
    headers = registry_headers()
    with urlopen(Request(ROOT + "manifests/" + digest, headers=headers), timeout=30) as response:
        if response.headers["Docker-Content-Digest"] != digest:
            raise SystemExit("Unexpected manifest digest")
        headers["Content-Type"] = response.headers["Content-Type"]
        manifest = response.read()
    tags = registry()
    check_order(version, tags, promoting=True)
    if tags.get(version) != digest:
        raise SystemExit("Version changed before promotion")
    req = Request(ROOT + "manifests/stable", method="PUT", headers=headers, data=manifest)
    with urlopen(req, timeout=30) as response:
        if response.headers["Docker-Content-Digest"] != digest:
            raise SystemExit("Unexpected digest during promotion")
    if wait_for_tag("stable", digest).get(version) != digest:
        raise SystemExit("Version and stable no longer match")
    summary(f"- `{IMAGE}:stable` → `{digest}`")


def verify(version):
    existing = os.getenv("EXISTING_DIGEST", "")
    digest = existing or os.environ["EXPECTED_DIGEST"]
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise SystemExit("Missing or invalid manifest digest")
    tags = wait_for_tag(version, digest)
    check_order(version, tags, promoting=True)
    ref = f"{IMAGE}:{version}"
    # Keep registry credentials out of the pull, including on the recovery path.
    with tempfile.TemporaryDirectory() as config:
        subprocess.run(["docker", "--config", config, "pull", ref], check=True, timeout=600)
    info = json.loads(docker("image", "inspect", ref))[0]
    if f"{IMAGE}@{digest}" not in info["RepoDigests"]:
        raise SystemExit("Downloaded manifest differs from the requested digest")
    image_id = info["Id"]
    if existing:
        # A new workflow run has no outputs from the original build. Require
        # the pinned manifest and the original three-commit test record.
        check_test(image_sources(info))
    elif image_id != os.environ["EXPECTED_ID"]:
        raise SystemExit("Downloaded image differs from tested image")
    summary(f"Verified anonymous download of `{ref}@{digest}`")
    smoke(image_id)
    promote(version, digest)


def main(action):
    version = os.environ["CUSTOM_VERSION"]
    number(version)
    if action == "verify":
        verify(version)
        return
    check_test(json.loads(Path("out/sources.json").read_text()))
    check_order(version, registry(first=True))
    if action == "push":
        image_id = Path("out/image.id").read_text().strip()
        login()
        digest = push(version, image_id)
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            print(f"digest={digest}\nimage_id={image_id}", file=output)


if __name__ == "__main__":
    main(sys.argv[1])
