"""Проверка образов на бастионе Toolforge без перезапуска заданий."""

import json
import subprocess
from pathlib import Path

TOOL = Path.home().name
JOBS = ("ruwiki-monitor", "ruwiki-executor", "rulesmap-update")


def check_images(tool, deployments, published, config):
    images = {item["metadata"]["name"]: item["spec"]["template"]["spec"]["containers"][0]["image"]
              for item in deployments}
    available = set(published.split())
    ok = config["reserve"] in available
    if not ok:
        print("Резервная сборка отсутствует в списке образов")
    for name in (tool, *JOBS):
        image = images.get(name, "")
        repository, _, digest = image.partition("@sha256:")
        if not image:
            status = "нет Deployment"
        elif not digest or image not in available:
            status = "нет текущего тега с этим digest"
        elif name in JOBS and repository == images.get(tool, "").partition("@")[0]:
            status = "общий тег с сайтом"
        elif name in JOBS and image != config["primary"]:
            status = "нет соответствия основной сборке в worker-images.json"
        else:
            status = "OK"
        print(f"{name}  {repository}  {digest[:12]}  {status}")
        if status != "OK":
            ok = False
    return ok


def main():
    deployments = subprocess.check_output(
        ["kubectl", "get", "deployments", TOOL, *JOBS, "--ignore-not-found", "-o", "json"], text=True
    )
    published = subprocess.check_output(["toolforge", "jobs", "images"], text=True)
    config = json.loads((Path.home() / ".config/ruwiki-works/worker-images.json").read_text())
    if not check_images(TOOL, json.loads(deployments)["items"], published, config):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
