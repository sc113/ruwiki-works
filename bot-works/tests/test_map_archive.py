import gzip
import json
from unittest.mock import Mock

import pytest

from deploy import archive_maps


def snapshot():
    return dict(metadata=dict(name='rulesmap-0123456789ab', namespace=archive_maps.NAMESPACE,
                              uid='123', resourceVersion='456'),
                data={'toolforge_wsgi.py': 'code'}, binaryData={'index.html.gz': 'eA=='})


def test_archive_keeps_rollback_references_and_rechecks_before_delete(tmp_path, monkeypatch):
    item = snapshot()
    monkeypatch.setattr(archive_maps, 'ARCHIVE', tmp_path)
    site = dict(kind='Deployment', metadata=dict(name='ruwiki-works'), spec={})
    old = dict(kind='ReplicaSet', spec=dict(replicas=0, configMap=dict(name=item['metadata']['name'])))
    kube = Mock(return_value=dict(items=[site, old]))
    monkeypatch.setattr(archive_maps, 'kube', kube)
    with pytest.raises(RuntimeError, match='используется'):
        archive_maps.archive(item)
    kube.assert_called_once_with('get', archive_maps.WORKLOADS, '-o', 'json')
    kube.return_value = dict(items=[site])
    archive_maps.archive(item)
    with gzip.open(next(tmp_path.iterdir()), 'rt', encoding='utf-8') as file:
        manifest = json.load(file)
    assert manifest['binaryData'] == item['binaryData'] and manifest['data'] == item['data']
    assert 'uid' not in manifest['metadata']
    assert kube.call_args.args[0] == 'delete'
    assert json.loads(kube.call_args.kwargs['body'])['preconditions'] == dict(uid='123', resourceVersion='456')
    item['data']['toolforge_wsgi.py'] = 'updated'
    with pytest.raises(RuntimeError, match='отличается'):
        archive_maps.archive(item)


def test_other_configmaps_are_never_archived():
    item = snapshot()
    item['metadata']['name'] = 'kube-root-ca.crt'
    assert not archive_maps.snapshot(item)
    item = snapshot()
    item['data']['other'] = 'new contents'
    assert not archive_maps.snapshot(item)
