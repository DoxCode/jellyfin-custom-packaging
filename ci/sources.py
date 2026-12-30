"""Resolve only the two approved DoxCode branches on a clean Actions runner."""
import base64
import json
import os
from pathlib import Path
import subprocess


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def proof_name(sources):
    return f"tested-{sources['web']}-{sources['server']}"


def main():
    sources = {"packaging": git("rev-parse", "HEAD")}
    if sources["packaging"] != os.environ["GITHUB_SHA"]:
        raise SystemExit("Unexpected Packaging checkout")
    modules = ["jellyfin-web", "jellyfin-server"]
    for module in modules:
        prefix = f"submodule.{module}."
        for key, expected in (("url", f"https://github.com/DoxCode/jellyfin-custom-{module.removeprefix('jellyfin-')}.git"),
                              ("branch", "master")):
            if git("config", "-f", ".gitmodules", "--get", prefix + key) != expected:
                raise SystemExit(f"Unexpected {key} for {module}")

    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    token = env.pop("SOURCE_TOKEN", "")
    if token:
        auth = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        print(f"::add-mask::{auth}", flush=True)
        env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="http.https://github.com/.extraheader",
                   GIT_CONFIG_VALUE_0=f"AUTHORIZATION: basic {auth}")
    subprocess.run(["git", "submodule", "update", "--init", "--remote", "--checkout", "--", *modules],
                   check=True, env=env)
    for module in modules:
        head = git("-C", module, "rev-parse", "HEAD")
        if head != git("-C", module, "rev-parse", "refs/remotes/origin/master"):
            raise SystemExit(f"{module} does not match origin/master")
        if git("-C", module, "rev-parse", "--is-shallow-repository") != "false":
            raise SystemExit(f"Incomplete history for {module}")
        sources[module.removeprefix("jellyfin-")] = head

    Path("out").mkdir(exist_ok=True)
    Path("out/sources.json").write_text(json.dumps(sources, indent=2))
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        print(f"proof={proof_name(sources)}", file=output)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
        for component, sha in sources.items():
            print(f"- [{component} `{sha}`](https://github.com/DoxCode/jellyfin-custom-{component}/commit/{sha})",
                  file=summary)


if __name__ == "__main__":
    main()
