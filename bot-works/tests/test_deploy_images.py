import pytest

from deploy.check_images import JOBS, check_images

WEB = "registry/tool/tool:latest@sha256:" + "a" * 64
WORKERS = "registry/tool/workers:latest@sha256:" + "b" * 64
RESERVE = "registry/tool/workers-reserve:latest@sha256:" + "f" * 64


def deployment(name, image):
    return {"metadata": {"name": name}, "spec": {"template": {"spec": {"containers": [{"image": image}]}}}}


@pytest.mark.parametrize("image, expected", [
    (WORKERS, True),
    (WORKERS.replace("b" * 64, "c" * 64), False),
    (WEB, False),
    (None, False),
])
def test_job_must_keep_its_own_published_image(image, expected):
    deployments = [deployment("tool", WEB), deployment(JOBS[0], WORKERS), deployment(JOBS[1], WORKERS)]
    if image:
        deployments.append(deployment(JOBS[2], image))
    published = f"| tool/tool:latest | {WEB} |\n| tool/workers:latest | {WORKERS} |\n| reserve | {RESERVE} |"
    config = {"primary": WORKERS, "reserve": RESERVE}
    assert check_images("tool", deployments, published, config) is expected
    assert not check_images("tool", deployments, published.replace(RESERVE, ""), config)
