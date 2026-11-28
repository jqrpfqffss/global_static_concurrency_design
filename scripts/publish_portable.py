"""Publish a verified Windows build without replacing a user's existing release."""
import argparse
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


def publish(bundle, output, archive=None, *, expected_sha256=None, zip_only=False):
    """Stage on the destination volume and make the ZIP visible last.

    The directory rename claims a common basename for concurrent publishers.
    Windows rename fails if a destination exists. Never move or clean an
    existing user's directory, even when its name looks like a release.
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

        name = 'ECRA-Portable'
        while True:
            target = output / name
            zip_path = output / (name + '.zip')
            receipt_path = output / (name + '.zip.receipt.json')
            if not any(os.path.lexists(path) for path in (target, zip_path, receipt_path)):
                try:
                    if zip_only:
                        (stage / 'receipt.json').rename(receipt_path)
                    else:
                        copied.rename(target)
                    break
                except FileExistsError:
                    pass
            name = 'ECRA-Portable-' + uuid.uuid4().hex[:12]

        result = {} if zip_only else dict(bundle=str(target))
        if receipt is not None:
            if not zip_only:
                (stage / 'receipt.json').rename(receipt_path)
            candidate.rename(zip_path)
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
