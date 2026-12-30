"""Exercise the actual image with disposable volumes and a loopback-only port."""
import json
import os
import secrets
import subprocess
import sys
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True, timeout=180).strip()


def ready(container):
    for _ in range(90):
        state = json.loads(docker("inspect", "-f", "{{json .State}}", container))
        if not state["Running"] or state["Health"]["Status"] == "unhealthy":
            break
        if state["Health"]["Status"] == "healthy":
            port = docker("port", container, "8096/tcp").split(":")[-1]
            url = f"http://127.0.0.1:{port}"
            # The migration server can answer /health before the API is ready.
            try:
                if "ServerName" in request(url, "/System/Info/Public"):
                    return url
            except (OSError, ValueError):
                pass
        time.sleep(2)
    raise RuntimeError("Jellyfin failed its health check")


def request(base, path, body=None, token="", status=200, method=None):
    auth = 'MediaBrowser Client="CI", Device="Docker", DeviceId="smoke", Version="1"'
    if token:
        auth += f', Token="{token}"'
    req = Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                  headers={"Content-Type": "application/json", "Authorization": auth}, method=method)
    try:
        response = urlopen(req, timeout=15)
    except HTTPError as error:
        if error.code == status:
            return
        raise
    with response:
        if response.status != status:
            raise RuntimeError(f"{path} returned {response.status}, expected {status}")
        data = response.read()
        return json.loads(data) if data and response.headers.get_content_type() == "application/json" else data


def exercise(start, restart):
    base = start()
    request(base, "/health")
    if b"<html" not in request(base, "/web/").lower():
        raise RuntimeError("Web HTML missing")
    user = request(base, "/Startup/User")["Name"]
    password = secrets.token_urlsafe(24)
    request(base, "/Startup/User", {"Name": user, "Password": password}, status=204)
    request(base, "/Startup/Complete", {}, status=204)
    slider = "/Doxflix/Slider"
    config = "/System/Configuration/doxflix"
    request(base, slider, status=401)
    request(base, config, {}, status=401)

    def login(url):
        return request(url, "/Users/AuthenticateByName", {"Username": user, "Pw": password})["AccessToken"]

    token = login(base)
    settings = request(base, slider + "/Configuration", token=token)
    settings["Enabled"] = True
    request(base, slider + "/Configuration", settings, token, method="PUT")
    options = {"EnableSubtitleLanguageFilter": True, "SubtitleExtractionLanguages": ["es-ES", "en"]}
    request(base, config, options, token, status=204)
    base = restart()
    token = login(base)
    if not request(base, slider, token=token)["Enabled"]:
        raise RuntimeError("Slider settings did not persist")
    saved = request(base, config, token=token)
    if any(saved[key] != value for key, value in options.items()):
        raise RuntimeError("Subtitle settings did not persist")


def smoke(image):
    info = json.loads(docker("image", "inspect", image))[0]
    if (info["Os"], info["Architecture"]) != ("linux", "amd64"):
        raise RuntimeError("Expected linux/amd64")
    labels = info["Config"]["Labels"]
    if labels["org.opencontainers.image.version"] != (os.getenv("CUSTOM_VERSION") or "12.4-test"):
        raise RuntimeError("Unexpected image version")
    container = docker("run", "-d", "-p", "127.0.0.1::8096", "-v", "/config", "-v", "/cache", info["Id"])
    try:
        def restart():
            docker("restart", "-t", "30", container)
            return ready(container)

        exercise(lambda: ready(container), restart)
        for binary in ("ffmpeg", "ffprobe"):
            print(docker("exec", container, f"/usr/lib/jellyfin-ffmpeg/{binary}", "-version").splitlines()[0])
        for marker in ("/Doxflix/Slider", "SubtitleExtractionLanguages"):
            docker("exec", container, "grep", "-rqF", "--include=*.js", marker, "/jellyfin/jellyfin-web")
        print("Verified Jellyfin Custom", info["Id"])
    except Exception:
        logs = subprocess.run(["docker", "logs", "--tail", "100", container],
                              text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for line in logs.stdout.splitlines():
            if not any(key in line.lower() for key in ("token", "authorization", "password", "api_key")):
                print(line)
        raise
    finally:
        docker("rm", "-fv", container)


if __name__ == "__main__":
    smoke(sys.argv[1])
