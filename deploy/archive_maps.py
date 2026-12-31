"""Проверка старых резервных снимков карты на бастионе Toolforge."""
import argparse
import gzip
import json
import os
import re
import subprocess
from pathlib import Path

NAMESPACE = "tool-ruwiki-works"
ARCHIVE = Path.home() / ".config/ruwiki-works/map-archive"
WORKLOADS = "deployments,replicasets,statefulsets,daemonsets,replicationcontrollers,pods,jobs,cronjobs"


def kube(*args, body=None):
    return json.loads(subprocess.check_output(
        ["kubectl", "-n", NAMESPACE, *args], input=body, text=True, timeout=30))


def snapshot(item):
    meta = item["metadata"]
    return (meta["namespace"] == NAMESPACE and re.fullmatch(r"rulesmap-[0-9a-f]{12}", meta["name"])
            and not meta.get("ownerReferences") and not meta.get("deletionTimestamp")
            and set(item.get("data", {})) == {"toolforge_wsgi.py"}
            and set(item.get("binaryData", {})) == {"index.html.gz"})


def references():
    # Учитываются и шаблоны с нулём реплик, доступные для отката.
    items = kube("get", WORKLOADS, "-o", "json")["items"]
    if not any(item["kind"] == "Deployment" and item["metadata"]["name"] == "ruwiki-works" for item in items):
        raise RuntimeError("Deployment сайта не найден")
    return set(re.findall(r"rulesmap-[0-9a-f]{12}", json.dumps([item["spec"] for item in items])))


def archive(item):
    if not snapshot(item):
        raise ValueError("Неизвестный формат снимка")
    meta = item["metadata"]
    name = meta["name"]
    manifest = dict(apiVersion="v1", kind="ConfigMap", data=item["data"], binaryData=item["binaryData"],
                    metadata={k: meta[k] for k in ("name", "namespace", "labels", "annotations") if k in meta})
    ARCHIVE.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = ARCHIVE / (name + ".json.gz")
    if not path.exists():
        with gzip.open(path, "xt", encoding="utf-8") as out:
            json.dump(manifest, out)
    with gzip.open(path, "rt", encoding="utf-8") as saved:
        if json.load(saved) != manifest:
            raise RuntimeError("Содержимое архива отличается от снимка")
    if name in references():
        raise RuntimeError("Снимок снова используется")
    conditions = {key: meta[key] for key in ("uid", "resourceVersion")}
    kube("delete", "--raw", f"/api/v1/namespaces/{NAMESPACE}/configmaps/{name}", "-f", "-",
         body=json.dumps(dict(apiVersion="v1", kind="DeleteOptions", preconditions=conditions)))
    print("Перенесён в архив", path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-unused", action="store_true", help="Перенести неиспользуемые снимки на NFS")
    args = parser.parse_args()
    os.umask(0o077)
    maps = kube("get", "configmaps", "-o", "json")["items"]
    used = references()
    print("ConfigMap до проверки", len(maps))
    for item in maps:
        if snapshot(item):
            name = item["metadata"]["name"]
            print(name, "используется" if name in used else "нет ссылок")
            if args.archive_unused and name not in used:
                archive(item)


if __name__ == "__main__":
    main()
