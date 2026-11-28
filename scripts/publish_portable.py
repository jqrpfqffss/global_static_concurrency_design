"""Publish a verified Windows build without replacing a user's existing release."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import uuid


def sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


@contextmanager
def release_name(output):
    """Reserve one basename across directory-only, ZIP-only and paired publications."""
    name = 'ECRA-Portable'
    temporary = getattr(os, 'O_TEMPORARY', 0)
    while True:
        directory = output / name
        archive = output / (name + '.zip')
        receipt = output / (name + '.zip.receipt.json')
        targets = (directory, archive, receipt)
        if not any(os.path.lexists(path) for path in targets):
            claim = output / ('.' + name + '.publishing')
            try:
                handle = os.open(claim, os.O_CREAT | os.O_EXCL | os.O_WRONLY | temporary, 0o600)
            except FileExistsError:
                pass
            except PermissionError:
                if not os.path.lexists(claim):
                    raise
            else:
                try:
                    # A previous publisher may have finished between the first check and our claim.
                    if not any(os.path.lexists(path) for path in targets):
                        yield targets
                        return
                finally:
                    os.close(handle)
                    if not temporary:
                        claim.unlink()
        name = 'ECRA-Portable-' + uuid.uuid4().hex[:12]


def publish(bundle, output, archive=None, *, expected_sha256=None, zip_only=False):
    """Stage on the destination volume and make the ZIP visible last.

    Windows releases the exclusive name claim when its process handle closes.
    Final renames also refuse to replace existing files on Windows.
    """
    if zip_only and archive is None:
        raise ValueError('ZIP-only publication requires a verified archive')
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output, prefix='.ecra-publish-') as tmp:
        stage = Path(tmp)
        copied = stage / 'bundle'
        if not zip_only:
            manifest = json.loads((bundle / 'FILES.sha256.json').read_text('utf-8-sig'))
            shutil.copytree(bundle, copied)
            actual = {p.relative_to(copied).as_posix() for p in copied.rglob('*') if p.is_file()}
            if actual != set(manifest) | {'FILES.sha256.json'}:
                raise ValueError(f'Copied file inventory differs from the verified bundle: {copied}')
            for name, expected in manifest.items():
                if sha256(copied / name) != expected:
                    raise ValueError(f'Copied bundle file failed SHA-256: {name}')
        receipt = None
        if archive is not None:
            candidate = stage / 'release.zip'
            shutil.copyfile(archive, candidate)
            digest = expected_sha256.lower() if expected_sha256 else sha256(archive)
            if sha256(candidate) != digest:
                raise ValueError(f'Copied archive failed SHA-256: {candidate}')
            receipt = dict(source='ECRA extracted acceptance', sha256=digest, size=candidate.stat().st_size)
            (stage / 'receipt.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')

        with release_name(output) as (target, zip_path, receipt_path):
            result = {}
            if not zip_only:
                copied.rename(target)
                result['bundle'] = str(target)
            if receipt is not None:
                provisional_receipt = stage / 'receipt.json'
                receipt_identity = provisional_receipt.stat()
                provisional_receipt.rename(receipt_path)
                try:
                    candidate.rename(zip_path)
                except OSError:
                    if receipt_path.exists() and os.path.samestat(receipt_path.lstat(), receipt_identity):
                        receipt_path.rename(provisional_receipt)
                    raise
                result.update(zip=str(zip_path), **receipt)
            return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--archive', type=Path)
    parser.add_argument('--expected-sha256')
    parser.add_argument('--zip-only', action='store_true')
    args = parser.parse_args()
    print(json.dumps(publish(args.bundle, args.output, args.archive, expected_sha256=args.expected_sha256,
                             zip_only=args.zip_only), ensure_ascii=True))
