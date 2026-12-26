"""Backup exercises real filesystem state with an in-memory protocol boundary."""
import importlib.util
import hashlib
import json
import os
from pathlib import Path
import stat

import pytest

ROOT = Path(__file__).resolve().parents[1]
OWNER = 'a' * 64


@pytest.fixture
def library():
    spec = importlib.util.spec_from_file_location('rm_backup_checks', ROOT / 'library.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def archive_source(state):
    def call(op, args):
        if op == 'list':
            entry = {'id': 'doc', 'name': 'Notes', 'parent': '', 'type': 'file'}
            if state.get('version'):
                entry['version'] = state['version']
            return {'ok': True, 'result': {'entries': [entry], 'complete': True, 'backup_owner': state.get('owner', OWNER),
                                           'transport': state.get('transport', 'cloud')}}
        assert op == 'download'
        state['downloads'] = state.get('downloads', 0) + 1
        if state.get('during_download'):
            state['during_download']()
        data = state.get('data', b'original')
        Path(args['outPath']).write_bytes(data)
        return {'ok': True, 'result': {'bytes': len(data)}}
    return call


def test_backup_rejects_another_enrollment_even_for_identical_document_ids_and_versions(library, tmp_path):
    state = {'version': 'one'}
    call = archive_source(state)
    result = library.backup(call, tmp_path)
    assert result['complete'] and OWNER not in json.dumps(result)
    saved = (tmp_path / 'manifest.json').read_bytes()
    state.update(owner='b' * 64, data=b'new account')
    result = library.backup(call, tmp_path)
    assert not result['complete'] and result['errors'][0]['code'] == 'BACKUP_SOURCE_MISMATCH'
    assert result['removed_remote'] == [] and not result['skipped']
    assert state['downloads'] == 1 and (tmp_path / 'doc.zip').read_bytes() == b'original'
    assert (tmp_path / 'manifest.json').read_bytes() == saved
    assert OWNER not in json.dumps(result)


def test_source_switch_during_pagination_stops_before_publishing(library, tmp_path):
    def call(op, args):
        assert op == 'list'
        first = args['offset'] == 0
        return {'ok': True, 'result': {'backup_owner': OWNER if first else 'f' * 64,
                                         'entries': [{'id': 'one' if first else 'two', 'type': 'folder'}],
                                         'has_more': first, 'complete': True}}
    result = library.backup(call, tmp_path)
    assert result['errors'][0]['code'] == 'BACKUP_SOURCE_MISMATCH'
    assert not result['complete'] and not (tmp_path / 'manifest.json').exists()


def test_unrelated_legacy_manifest_cannot_be_claimed_or_reported_as_removals(library, tmp_path):
    prior = {'schema': 1, 'parent': None, 'documents': {'private-previous-id': {'bytes': 4}}}
    path = tmp_path / 'manifest.json'
    path.write_text(json.dumps(prior))
    state = {'version': 'new'}
    result = library.backup(archive_source(state), tmp_path)
    assert not result['complete'] and result['errors'][0]['code'] == 'BACKUP_SOURCE_MISMATCH'
    assert 'private-previous-id' not in json.dumps(result)
    assert not state.get('downloads') and json.loads(path.read_text()) == prior


def test_legacy_manifest_with_a_digest_still_needs_fresh_source_verification(library, tmp_path):
    state = {'version': 'same'}
    call = archive_source(state)
    assert library.backup(call, tmp_path)['complete']
    path = tmp_path / 'manifest.json'
    legacy = json.loads(path.read_text())
    del legacy['source']
    path.write_text(json.dumps(legacy))
    state['data'] = b'different account'
    result = library.backup(call, tmp_path)
    assert not result['complete'] and result['errors'][0]['code'] == 'LOCAL_CONFLICT'
    assert json.loads(path.read_text()) == legacy
    assert (tmp_path / 'doc.zip').read_bytes() == b'original'
    state['data'] = b'original'
    assert library.backup(call, tmp_path)['complete']
    assert json.loads(path.read_text())['source'] == {'transport':'cloud', 'owner':OWNER}


@pytest.mark.skipif(os.name != 'posix', reason='POSIX mode bits')
def test_backup_private_even_with_a_permissive_umask(library, tmp_path):
    destination = tmp_path / 'backup'
    previous = os.umask(0)
    try:
        assert library.backup(archive_source({}), destination)['complete']
        assert stat.S_IMODE(destination.stat().st_mode) == 0o700
        for name in ('manifest.json', 'doc.zip'):
            assert stat.S_IMODE((destination / name).stat().st_mode) == 0o600
        # Replacing an old permissive manifest must also tighten its mode.
        (destination / 'manifest.json').chmod(0o644)
        assert library.backup(archive_source({}), destination)['complete']
        assert stat.S_IMODE((destination / 'manifest.json').stat().st_mode) == 0o600
    finally:
        os.umask(previous)


@pytest.mark.parametrize('version', ['one', 'two', None])
def test_changed_archive_is_neither_skipped_nor_replaced(library, tmp_path, version):
    state = {'version': 'one' if version else None, 'transport': 'cloud' if version else 'usb'}
    call = archive_source(state)
    assert library.backup(call, tmp_path)['complete']
    target = tmp_path / 'doc.zip'
    target.write_bytes(b'modified')  # Same size as the original archive.
    state['version'] = version
    result = library.backup(call, tmp_path)
    assert not result['complete'] and not result['skipped'] and not result['downloaded']
    assert result['errors'][0]['code'] == 'LOCAL_CONFLICT'
    assert target.read_bytes() == b'modified' and state['downloads'] == 1
    doc = json.loads((tmp_path / 'manifest.json').read_text())['documents']['doc']
    assert doc['sha256'] == hashlib.sha256(b'original').hexdigest()


def test_archive_is_rechecked_after_a_slow_download(library, tmp_path):
    state = {'version': 'one'}
    call = archive_source(state)
    assert library.backup(call, tmp_path)['complete']
    target = tmp_path / 'doc.zip'
    state.update(version='two', data=b'new version', during_download=lambda: target.write_bytes(b'modified'))
    result = library.backup(call, tmp_path)
    assert not result['complete'] and result['errors'][0]['code'] == 'LOCAL_CONFLICT'
    assert target.read_bytes() == b'modified'
    assert json.loads((tmp_path / 'manifest.json').read_text())['documents']['doc']['version'] == 'one'


def test_missing_managed_archive_cannot_overwrite_a_new_local_copy(library, tmp_path):
    state = {'version': 'one'}
    call = archive_source(state)
    assert library.backup(call, tmp_path)['complete']
    target = tmp_path / 'doc.zip'
    target.unlink()
    state['during_download'] = lambda: target.write_bytes(b'local copy')
    result = library.backup(call, tmp_path)
    assert not result['complete'] and result['errors'][0]['code'] == 'LOCAL_CONFLICT'
    assert target.read_bytes() == b'local copy'
    assert sorted(p.name for p in tmp_path.iterdir()) == ['doc.zip', 'manifest.json']


def test_verified_archive_refresh_records_the_new_digest(library, tmp_path):
    state = {'version': 'one'}
    call = archive_source(state)
    assert library.backup(call, tmp_path)['complete']
    state.update(version='two', data=b'new copy')
    result = library.backup(call, tmp_path)
    assert result['complete'] and result['downloaded'] == 1
    doc = json.loads((tmp_path / 'manifest.json').read_text())['documents']['doc']
    assert doc['version'] == 'two' and doc['sha256'] == hashlib.sha256(b'new copy').hexdigest()
    assert (tmp_path / 'doc.zip').read_bytes() == b'new copy'
    assert library.backup(call, tmp_path)['skipped'] == 1 and state['downloads'] == 2


@pytest.mark.parametrize('same', [True, False])
def test_legacy_archives_need_matching_download_before_adopting_a_digest(library, tmp_path, same):
    state = {'version': 'one'}
    call = archive_source(state)
    target = tmp_path / 'doc.zip'
    original = b'original' if same else b'modified'
    target.write_bytes(original)
    path = tmp_path / 'manifest.json'
    path.write_text(json.dumps({'schema': 1, 'parent': None, 'documents': {
        'doc': {'id': 'doc', 'version': 'one', 'file': 'doc.zip', 'bytes': 8}}}))
    result = library.backup(call, tmp_path)
    assert state.get('downloads') == 1 and target.read_bytes() == original
    assert result['complete'] is same
    doc = json.loads(path.read_text())['documents']['doc']
    if same:
        assert doc['sha256'] == hashlib.sha256(original).hexdigest()
        assert library.backup(call, tmp_path)['skipped'] == 1
    else:
        assert result['errors'][0]['code'] == 'LOCAL_CONFLICT' and 'sha256' not in doc


def test_incremental_backup_reuses_verified_file_and_reports_missing_items(tmp_path):
    spec = importlib.util.spec_from_file_location('rm_library_test', ROOT / 'library.py')
    library = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(library)
    state = {'entries': [
        {'id':'folder','type':'folder','name':'Folder','parent':''},
        {'id':'doc','type':'file:notebook','name':'Notes','parent':'folder','version':'version-one'}
    ]}
    downloads = []
    def call(op,args):
        if op == 'list': return {'ok':True,'result':dict(state, backup_owner=OWNER, matched=len(state['entries']),truncated=False,complete=True)}
        if op == 'download':
            downloads.append(args['id'])
            Path(args['outPath']).write_bytes(b'archive-test-content')
            return {'ok':True,'result':{'written':args['outPath'],'bytes':20,'kind':'archive'}}
        raise AssertionError(op)
    dest = tmp_path / 'backup'
    first = library.backup(call, dest, parent='folder')
    assert first['complete'] is True and first['downloaded'] == 1
    second = library.backup(call, dest, parent='folder')
    assert second['skipped'] == 1 and downloads == ['doc']
    state['entries'] = []
    third = library.backup(call, dest, parent='folder')
    assert third['removed_remote'] == ['doc']
    assert (dest / 'doc.zip').exists(), 'backups must never delete local copies'


def test_backup_refuses_concurrent_writer(tmp_path):
    import pytest
    spec = importlib.util.spec_from_file_location('rm_library_lock_test', ROOT/'library.py')
    library=importlib.util.module_from_spec(spec); spec.loader.exec_module(library)
    (tmp_path/'.backup.lock').write_text('active operation',encoding='utf-8')
    with pytest.raises(RuntimeError, match='lock'):
        library.backup(lambda *a: pytest.fail('must not call cloud while backup is locked'), tmp_path)


def test_scoped_backup_manifest_omits_unrelated_folder_metadata(tmp_path):
    import json
    spec = importlib.util.spec_from_file_location('rm_library_scope_test', ROOT / 'library.py')
    library = importlib.util.module_from_spec(spec); spec.loader.exec_module(library)
    entries = [
        {'id': 'scope', 'type': 'folder', 'name': 'Scratch', 'parent': ''},
        {'id': 'child', 'type': 'folder', 'name': 'Child', 'parent': 'scope'},
        {'id': 'unrelated', 'type': 'folder', 'name': 'Private unrelated folder', 'parent': ''},
    ]
    result = library.backup(lambda *a: {'ok': True, 'result': {'backup_owner': OWNER, 'entries': entries, 'complete': True}}, tmp_path, parent='scope')
    assert result['complete'] is True
    manifest = json.loads((tmp_path / 'manifest.json').read_text())
    assert {e['id'] for e in manifest['folders']} == {'scope', 'child'}


def test_backup_preserves_immutable_cache_and_follows_cloud_cursor(tmp_path):
    spec = importlib.util.spec_from_file_location('rm_library_cursor_test', ROOT / 'library.py')
    library = importlib.util.module_from_spec(spec); spec.loader.exec_module(library)
    calls = []
    def call(op, args):
        calls.append(dict(args))
        entry = {'id': 'folder-' + str(len(calls)), 'type': 'folder', 'parent': ''}
        return {'ok': True, 'result': {'backup_owner': OWNER, 'entries': [entry], 'matched': 2, 'complete': True,
            'has_more': len(calls) == 1, 'next_offset': 1 if len(calls) == 1 else None,
            'next_cursor': 'opaque-cloud-cursor' if len(calls) == 1 else None}}
    result = library.backup(call, tmp_path)
    assert result['complete'] is True and len(calls) == 2
    assert not any(args.get('refresh') for args in calls), 'Cloud root is always fresh; immutable cache need not be cleared'
    assert calls[1]['cursor'] == 'opaque-cloud-cursor'


def test_backup_stops_on_repeated_pages_without_claiming_remote_removals(tmp_path):
    import json
    spec = importlib.util.spec_from_file_location('rm_library_repeated_test', ROOT / 'library.py')
    library = importlib.util.module_from_spec(spec); spec.loader.exec_module(library)
    (tmp_path / 'manifest.json').write_text(json.dumps({'schema': 1, 'parent': None, 'documents': {'old-doc': {}}}))
    calls = []
    def call(op, args):
        calls.append(args)
        return {'ok': True, 'result': {'backup_owner': OWNER, 'entries': [{'id': 'folder', 'type': 'folder', 'parent': ''}],
                                     'matched': 2, 'truncated': True}}
    result = library.backup(call, tmp_path)
    assert len(calls) == 2, 'Repeated pages must not cause 1000 duplicate network walks'
    assert result['complete'] is False and result['removed_remote'] == []
    assert any(error['code'] == 'LIBRARY_CHANGED' for error in result['errors'])


def test_backup_rejects_unfulfilled_listing_total(tmp_path):
    import json
    spec = importlib.util.spec_from_file_location('rm_library_total_test', ROOT / 'library.py')
    library = importlib.util.module_from_spec(spec); spec.loader.exec_module(library)
    (tmp_path / 'manifest.json').write_text(json.dumps({'schema': 1, 'parent': None, 'documents': {'old-doc': {}}}))
    result = library.backup(lambda *a: {'ok': True, 'result': {'backup_owner': OWNER, 'entries': [], 'matched': 1, 'complete': True}}, tmp_path)
    assert result['complete'] is False and result['removed_remote'] == []
    assert result['errors'][0]['code'] == 'PARTIAL_LIBRARY'



def test_unversioned_backup_advances_across_batches_and_refreshes_next_pass(tmp_path):
    spec = importlib.util.spec_from_file_location('rm_library_local_batch', ROOT / 'library.py')
    library = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(library)
    entries = [{'id': name, 'name': name, 'parent': '', 'type': 'file'} for name in ('a', 'b', 'c')]
    downloads = []

    def call(op, args):
        if op == 'list':
            return {'ok': True, 'result': {'transport': 'usb', 'backup_owner': OWNER, 'entries': entries, 'complete': True}}
        downloads.append(args['id'])
        Path(args['outPath']).write_bytes(b'archive')
        return {'ok': True, 'result': {'bytes': 7}}

    passes = [library.backup(call, tmp_path, max_items=1) for _ in range(3)]
    assert [result['pending'] for result in passes] == [2, 1, 0]
    assert [result['complete'] for result in passes] == [False, False, True]
    assert downloads == ['a', 'b', 'c']
    # Unlike immutable cloud versions, a local copy is valid only within this pass.
    assert library.backup(call, tmp_path)['downloaded'] == 3
    assert downloads == ['a', 'b', 'c'] * 2


def test_unversioned_resume_rechecks_files_metadata_and_transport(tmp_path):
    spec = importlib.util.spec_from_file_location('rm_library_local_recheck', ROOT / 'library.py')
    library = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(library)
    entries = [{'id': name, 'name': name, 'parent': '', 'type': 'file'} for name in ('a', 'b', 'c')]
    transport = 'ssh'
    downloads = []

    def call(op, args):
        if op == 'list':
            return {'ok': True, 'result': {'transport': transport, 'backup_owner': OWNER, 'entries': entries, 'complete': True}}
        downloads.append(args['id'])
        Path(args['outPath']).write_bytes(b'archive')
        return {'ok': True, 'result': {'bytes': 7}}

    assert library.backup(call, tmp_path, max_items=2)['pending'] == 1
    (tmp_path / 'a.zip').unlink()
    entries[1]['name'] = 'renamed'
    assert library.backup(call, tmp_path, max_items=2)['pending'] == 1
    assert downloads == ['a', 'b', 'a', 'b']
    transport = 'usb'
    result = library.backup(call, tmp_path)
    assert result['errors'][0]['code'] == 'BACKUP_SOURCE_MISMATCH' and not result['downloaded']
    assert library.backup(call, tmp_path / 'usb')['downloaded'] == 3


def test_backup_rejects_version_drift_and_keeps_prior_archive_and_folders(tmp_path):
    import json
    spec = importlib.util.spec_from_file_location('rm_library_drift', ROOT / 'library.py')
    library = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(library)
    folder = {'id': 'f', 'type': 'folder', 'name': 'Folder', 'parent': ''}
    entry = {'id': 'd', 'type': 'file:notebook', 'parent': 'f', 'version': 'original'}
    downloaded_version = 'original'

    def call(op, args):
        if op == 'list':
            return {'ok': True, 'result': {'backup_owner': OWNER, 'entries': [folder, entry], 'complete': True}}
        Path(args['outPath']).write_bytes(downloaded_version.encode())
        return {'ok': True, 'result': {'bytes': len(downloaded_version), 'version': downloaded_version}}

    assert library.backup(call, tmp_path)['complete'] is True
    entry['version'] = 'listed'
    downloaded_version = 'changed-during-backup'
    changed = library.backup(call, tmp_path)
    assert changed['complete'] is False and changed['errors'][0]['code'] == 'VERSION_CONFLICT'
    assert (tmp_path / 'd.zip').read_bytes() == b'original'
    failed = library.backup(lambda *args: {'ok': False, 'code': 'UNREACHABLE'}, tmp_path)
    assert failed['complete'] is False and failed['removed_remote'] == []
    manifest = json.loads((tmp_path / 'manifest.json').read_text())
    assert manifest['folders'] == [folder] and manifest['documents']['d']['version'] == 'original'


def test_missing_folder_cannot_produce_a_complete_scoped_backup(tmp_path):
    spec = importlib.util.spec_from_file_location('rm_library_missing_scope', ROOT / 'library.py')
    library = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(library)
    def call(op, args):
        assert op == 'list'
        return {'ok': True, 'result': {'backup_owner': OWNER, 'complete': True, 'entries': [
            {'id': 'doc', 'type': 'file:notebook', 'parent': ''}]}}
    result = library.backup(call, tmp_path, parent='doc')
    assert result['complete'] is False
    assert result['downloaded'] == 0 and result['errors'][0]['code'] == 'NOT_FOLDER'
