import io
import json
from unittest.mock import patch
from urllib.error import HTTPError

import pytest

from deploy import recover_workers as guard

PRIMARY = "registry/tool/workers:latest@sha256:" + "a" * 64
RESERVE = "registry/tool/workers-reserve:latest@sha256:" + "b" * 64


def response(value):
    return io.BytesIO(json.dumps(value).encode())


def deployment(image=PRIMARY, ready=0):
    return {
        "metadata": {"resourceVersion": "23"},
        "spec": {"replicas": 1, "selector": {"matchLabels": {"job": "test"}},
                 "template": {"spec": {"containers": [{"image": image}]}}},
        "status": {"readyReplicas": ready},
    }


def pod(reason="ImagePullBackOff", image=PRIMARY):
    return {"metadata": {}, "spec": {"containers": [{"image": image}]},
            "status": {"containerStatuses": [{"state": {"waiting": {"reason": reason}}}]}}


@pytest.mark.parametrize("current,pods", [
    (deployment(), []),
    (deployment(), [pod(), pod()]),
    (deployment(), [pod("CrashLoopBackOff")]),
    (deployment(), [pod(image=RESERVE)]),
    (deployment(ready=1), [pod()]),
    (deployment(RESERVE), [pod()]),
])
def test_guard_ignores_other_failures_and_rollouts(current, pods):
    assert not guard.blocked(current, pods, PRIMARY)


def run_guard():
    guard.recover("ruwiki-executor", "tool", "https://cluster", None, PRIMARY, RESERVE)


def test_only_confirmed_missing_image_is_replaced():
    missing = HTTPError("url", 404, "", {}, response({"errors": [{"code": "NOT_FOUND"}]}))
    replies = [response(deployment()), response({"items": [pod()]}), missing,
               response({"digest": RESERVE.split("@")[1]}), response(deployment(RESERVE))]
    with patch.object(guard, "urlopen", side_effect=replies) as request:
        run_guard()
    update = request.call_args.args[0]
    assert update.method == "PATCH"
    assert update.full_url.endswith("/deployments/ruwiki-executor")
    assert [(op["op"], op["value"]) for op in json.loads(update.data)] == [
        ("test", "23"), ("test", PRIMARY), ("replace", RESERVE)]


@pytest.mark.parametrize("primary_available", [True, False])
def test_no_patch_if_primary_exists_or_reserve_is_missing(primary_available):
    replies = [response(deployment()), response({"items": [pod()]})]
    with patch.object(guard, "urlopen", side_effect=replies) as request, \
            patch.object(guard, "published", side_effect=[primary_available, False]):
        if primary_available:
            run_guard()
        else:
            with pytest.raises(ValueError, match="Missing reserve"):
                run_guard()
    assert request.call_count == 2


def test_registry_outage_is_not_a_missing_image():
    error = HTTPError("url", 503, "", {}, None)
    with patch.object(guard, "urlopen", side_effect=error), pytest.raises(HTTPError):
        guard.published(PRIMARY)
