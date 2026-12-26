"""Resumable, non-destructive document backups with explicit coverage."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile


def atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Create privately from the first byte, even under a permissive umask.
    temp = tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                       prefix='.' + path.name + '.', suffix='.tmp', delete=False)
    try:
        with temp:
            json.dump(data, temp, ensure_ascii=False, indent=2)
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def _digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _matches_archive(path, record, expected):
    try:
        return (record.get('file') == path.name and not path.is_symlink() and path.is_file()
                and path.stat().st_size == record.get('bytes') and _digest(path) == expected)
    except OSError:
        return False


def backup(call, destination, parent=None, max_items=200):
    """One writer per destination; never silently clear a possibly active lock."""
    root = Path(destination).expanduser().resolve()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = root / '.backup.lock'
    try:
        handle = open(lock, 'x', encoding='utf-8', opener=lambda path, flags: os.open(path, flags, 0o600))
    except FileExistsError:
        raise RuntimeError('Backup lock exists. Wait for the active run; after a crash, confirm no run is active before removing .backup.lock.') from None
    try:
        with handle:
            handle.write(str(os.getpid()))
        return _backup(call, root, parent, max_items)
    finally:
        lock.unlink(missing_ok=True)


def _backup(call, destination, parent=None, max_items=200):
    """Mirror document archives by immutable ID; manifest retains folder metadata."""
    manifest_path = destination / 'manifest.json'
    if manifest_path.is_symlink():
        raise ValueError('Backup manifest must be a regular file in the backup directory')
    existing_manifest = manifest_path.exists()
    if existing_manifest:
        previous = json.loads(manifest_path.read_text(encoding='utf-8'))
        if previous.get('schema') != 1:
            raise ValueError('Unsupported backup manifest; choose a different destination')
        if previous.get('parent') != parent:
            raise ValueError('Backup scope differs from existing manifest; choose a different destination')
    else:
        previous = {'schema': 1, 'parent': parent, 'documents': {}}
    docs = dict(previous.get('documents', {}))
    source = previous.get('source')
    legacy = existing_manifest and 'source' not in previous
    mismatch = {'code': 'BACKUP_SOURCE_MISMATCH',
                'error': 'Backup source changed or cannot be matched. Use the original source or a new destination.'}
    downloaded = skipped = 0

    def interrupted(errors):
        # Never expose another source's IDs or reconcile its old manifest.
        return {'destination': str(destination), 'manifest': str(manifest_path), 'complete': False,
                'downloaded': downloaded, 'skipped': skipped, 'pending': 0, 'errors': errors,
                'removed_remote': [], 'results': []}

    def valid_source(value):
        return (isinstance(value, dict) and value.get('transport') in ('cloud', 'usb', 'ssh')
                and isinstance(value.get('owner'), str) and re.fullmatch('[0-9a-f]{64}', value['owner']))

    if 'source' in previous and not valid_source(source):
        return interrupted([mismatch])
    entries, listing_errors, seen = [], [], set()
    offset = 0
    cursor = None
    transport = None
    for _ in range(1000):
        # Cloud always refreshes the root; retain cached immutable metadata.
        request = {'limit': 200, 'offset': offset, 'refresh': False, 'include_tags': False}
        if source:
            request['expected_source'] = source
        if cursor is not None:
            request['cursor'] = cursor
        response = call('list', request)
        if not response.get('ok'):
            if response.get('code') in ('BACKUP_SOURCE_MISMATCH', 'SOURCE_UNAVAILABLE'):
                return interrupted([mismatch])
            listing_errors.append({'code': response.get('code', 'LIST_FAILED'), 'error': response.get('error', 'List failed')})
            break
        page = response['result']
        transport = page.get('transport', 'cloud')
        current = {'transport': transport, 'owner': page.get('backup_owner')}
        if not valid_source(current) or (source and current != source):
            return interrupted([mismatch])
        source = current
        if page.get('walkErrors') or page.get('complete') is False:
            listing_errors.append({'code': 'PARTIAL_LIBRARY', 'error': 'Some library metadata could not be read'})
        batch = page.get('entries', [])
        repeated = False
        for entry in batch:
            if entry['id'] in seen:
                listing_errors.append({'code': 'LIBRARY_CHANGED', 'id': entry['id']})
                repeated = True
            else:
                entries.append(entry)
                seen.add(entry['id'])
        if repeated:
            break
        if not page.get('truncated') and not page.get('has_more'):
            if 'matched' in page and page['matched'] != len(seen):
                listing_errors.append({'code': 'PARTIAL_LIBRARY', 'error': 'Listing total does not match collected unique entries'})
            break
        if not batch:
            listing_errors.append({'code': 'EMPTY_PAGE'})
            break
        offset += len(batch)
        cursor = page.get('next_cursor')
    else:
        listing_errors.append({'code': 'PAGE_LIMIT'})
    if not transport or (legacy and listing_errors):
        return interrupted(listing_errors)
    local = transport in ('usb', 'ssh')
    known_ids = set(docs) | {folder['id'] for folder in previous.get('folders', [])}
    progress = previous.get('local_progress', {})
    if legacy:
        # Older manifests have no authenticated owner. Require a complete
        # matching inventory and recheck archived bytes against fresh copies.
        if not known_ids.issubset(seen) or progress.get('transport', transport) != transport:
            return interrupted([mismatch])
        for record in docs.values():
            if 'sha256' in record:
                record['verify_source'] = True
        progress = {}
    elif local and known_ids and not listing_errors and known_ids.isdisjoint(seen):
        # A different tablet may be connected at the same USB or SSH address.
        return interrupted([mismatch])
    selected_parents = {parent} if parent is not None else None
    if selected_parents is not None:
        for _ in range(len(entries) + 1):
            old = len(selected_parents)
            selected_parents.update(e['id'] for e in entries if e.get('type') == 'folder' and e.get('parent') in selected_parents)
            if len(selected_parents) == old:
                break
    folders = [e for e in entries if e.get('type') == 'folder'
               and (selected_parents is None or e['id'] in selected_parents)]
    if listing_errors:
        # A partial walk cannot establish which folders have disappeared.
        known = {e['id']: e for e in previous.get('folders', [])}
        known.update((e['id'], e) for e in folders)
        folders = list(known.values())
    selected = [e for e in entries if e.get('type') != 'folder' and not e.get('deleted') and e.get('parent') != 'trash'
                and (selected_parents is None or e.get('parent') in selected_parents)]
    # USB and SSH have no immutable versions. Remember completed items only
    # while this pass is unfinished, or every batch would repeat its first N.
    manifest = {'schema': 1, 'parent': parent, 'source': source, 'documents': docs, 'folders': folders}
    completed = set(progress.get('ids', [])) if local and progress.get('transport') == transport else set()
    if local:
        manifest['local_progress'] = {'transport': transport, 'ids': sorted(completed)}
    results, errors = [], list(listing_errors)
    if parent and not listing_errors and not any(e['id'] == parent for e in folders):
        errors.append({'id': parent, 'code': 'NOT_FOLDER' if parent in seen else 'NOT_FOUND',
                       'error': 'Backup scope is not an available folder. Check the folder ID.'})
    limit = max(1, min(int(max_items), 5000))
    for entry in selected:
        entry_id = entry['id']
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', entry_id):
            errors.append({'id': entry_id, 'code': 'BAD_ID'})
            continue
        target = destination / (entry_id + '.zip')
        old = docs.get(entry_id, {})
        version = entry.get('version')
        resumed = entry_id in completed and all(old.get(k) == v for k, v in entry.items())
        exists = target.is_symlink() or target.exists()
        conflict = {'id': entry_id, 'code': 'LOCAL_CONFLICT',
                    'error': 'Local archive differs or cannot be verified. Preserve it and choose a new destination or move it aside.'}
        if exists:
            if not old:
                errors.append({'id': entry_id, 'code': 'EXISTS', 'error': 'Unmanaged target already exists'})
                continue
            if 'sha256' in old:
                if not _matches_archive(target, old, old['sha256']):
                    errors.append(conflict)
                    continue
                if not old.get('verify_source') and ((version and version == old.get('version')) or resumed):
                    skipped += 1
                    results.append({'id': entry_id, 'status': 'resumed' if resumed else 'unchanged'})
                    continue
        if downloaded >= limit:
            results.append({'id': entry_id, 'status': 'pending'})
            continue
        # Local transports deliberately never overwrite. Stage for every
        # transport, verify bytes, then publish only a manifest-owned replacement.
        with tempfile.TemporaryDirectory(prefix='.backup-', dir=destination) as temp:
            staged = Path(temp) / (entry_id + '.zip')
            response = call('download', {'id': entry_id, 'outPath': str(staged), 'format': 'archive',
                                         'overwrite': False, 'expected_source': source})
            if response.get('code') in ('BACKUP_SOURCE_MISMATCH', 'SOURCE_UNAVAILABLE'):
                return interrupted([mismatch])
            result = response.get('result', {})
            if not response.get('ok') or staged.is_symlink() or not staged.is_file() or staged.stat().st_size != result.get('bytes'):
                errors.append({'id': entry_id, 'code': response.get('code', 'READBACK_FAILED'), 'error': response.get('error', 'Archive download not verified')})
                continue
            if version and result.get('version', version) != version:
                errors.append({'id': entry_id, 'code': 'VERSION_CONFLICT', 'error': 'Document changed after listing. Rerun backup to refresh.'})
                continue
            staged.chmod(0o600)
            digest = _digest(staged)
            if exists:
                # A user may have edited the archive during the transfer.
                # Legacy manifests lack a digest, so only adopt an existing
                # file if it matches this fresh download byte for byte.
                replace = 'sha256' in old and not old.get('verify_source')
                if not _matches_archive(target, old, old['sha256'] if replace else digest):
                    errors.append(conflict)
                    continue
                if replace:
                    os.replace(staged, target)
            else:
                # Exclusive publication also protects a file created after our
                # earlier existence check. Do not downgrade to an unsafe copy.
                try:
                    os.link(staged, target)
                except FileExistsError:
                    errors.append(conflict)
                    continue
        docs[entry_id] = {**entry, 'bytes': result['bytes'], 'file': target.name, 'sha256': digest}
        downloaded += 1
        results.append({'id': entry_id, 'status': 'downloaded'})
        if local and entry_id not in completed:
            completed.add(entry_id)
            manifest['local_progress']['ids'].append(entry_id)
        atomic_json(manifest_path, manifest)
    removed = sorted(set(docs) - {e['id'] for e in selected}) if not listing_errors else []
    pending = sum(r['status'] == 'pending' for r in results)
    if not errors and not pending:
        manifest.pop('local_progress', None)
    manifest['removed_remote'] = removed
    if not (legacy and errors and not downloaded):
        atomic_json(manifest_path, manifest)
    return {'destination': str(destination), 'manifest': str(manifest_path), 'complete': not errors and not pending,
            'downloaded': downloaded, 'skipped': skipped, 'pending': pending, 'errors': errors,
            'removed_remote': removed, 'results': results, 'note': 'Remote removals are reported only; local archives are never deleted. Files are a best-effort snapshot, not an atomic whole-library snapshot.'}
