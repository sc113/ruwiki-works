"""Подменить удалённый образ остановившегося задания проверенной сборкой той же версии."""

import json
import re
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from toolforge_app.recovery import cluster_connection

JOBS = ("ruwiki-monitor", "ruwiki-executor", "rulesmap-update")
REGISTRY = "tools-harbor.wmcloud.org"
CONFIG = ".config/ruwiki-works/worker-images.json"


def published(image):
    _, project, artifact = image.split("/")
    repo, digest = artifact.split(":latest@")
    url = f"https://{REGISTRY}/api/v2.0/projects/{project}/repositories/{repo}/artifacts/{digest}"
    try:
        with urlopen(url, timeout=6) as response:
            if json.load(response)["digest"] != digest:
                raise ValueError("Unexpected registry digest")
    except HTTPError as exc:
        if exc.code == 404 and json.load(exc)["errors"][0]["code"] == "NOT_FOUND":
            return False
        raise
    return True


def blocked(deployment, pods, primary):
    spec = deployment["spec"]
    containers = spec["template"]["spec"]["containers"]
    if (spec["replicas"] != 1 or len(containers) != 1 or containers[0]["image"] != primary
            or deployment["status"].get("readyReplicas") or len(pods) != 1):
        return False
    pod = pods[0]
    statuses = pod["status"].get("containerStatuses", [])
    return (not pod["metadata"].get("deletionTimestamp") and len(statuses) == 1
            and pod["spec"]["containers"][0]["image"] == primary
            and statuses[0]["state"].get("waiting", {}).get("reason") in {"ImagePullBackOff", "ErrImagePull"})


def recover(name, namespace, server, context, primary, reserve):
    if name not in JOBS:
        raise ValueError("Unknown job")
    url = f"{server}/apis/apps/v1/namespaces/{namespace}/deployments/{name}"
    with urlopen(url, context=context, timeout=5) as response:
        deployment = json.load(response)
    if deployment["status"].get("readyReplicas"):
        return
    labels = deployment["spec"]["selector"]["matchLabels"]
    query = urlencode({"labelSelector": ",".join(f"{key}={value}" for key, value in labels.items())})
    with urlopen(f"{server}/api/v1/namespaces/{namespace}/pods?{query}", context=context, timeout=5) as response:
        pods = json.load(response)["items"]
    if not blocked(deployment, pods, primary) or published(primary):
        return
    if not published(reserve):
        raise ValueError("Missing reserve")
    # При параллельном обновлении кластера отменить замену до следующей проверки.
    path = "/spec/template/spec/containers/0/image"
    patch = [
        dict(op="test", path="/metadata/resourceVersion", value=deployment["metadata"]["resourceVersion"]),
        dict(op="test", path=path, value=primary),
        dict(op="replace", path=path, value=reserve),
    ]
    request = Request(url, method="PATCH", data=json.dumps(patch).encode(),
                      headers={"Content-Type": "application/json-patch+json"})
    with urlopen(request, context=context, timeout=8) as response:
        if json.load(response)["spec"]["template"]["spec"]["containers"][0]["image"] != reserve:
            raise ValueError("Unconfirmed image change")
    print(name, "switched to reserve", reserve)


def main():
    directory, server, context = cluster_connection()
    namespace = "tool-" + directory.name
    images = json.loads((directory / CONFIG).read_text())
    primary, reserve = images["primary"], images["reserve"]
    prefix = re.escape(f"{REGISTRY}/{namespace}/workers")
    suffix = r":latest@sha256:[0-9a-f]{64}"
    if not (re.fullmatch(prefix + "(-next)?" + suffix, primary)
            and re.fullmatch(prefix + "-reserve(-next)?" + suffix, reserve)):
        raise ValueError("Unexpected worker image")
    failed = False
    for name in JOBS:
        try:
            recover(name, namespace, server, context, primary, reserve)
        except (OSError, ValueError, KeyError) as exc:
            print(name, type(exc).__name__, getattr(exc, "code", ""), file=sys.stderr)
            failed = True
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
