"""Build a StrikeLines release: dist/StrikeLines-<version>.zip and dist/latest.json.

    python tools/make_release.py

Reads the version from scripts/strike_lines.py and the notes from the matching
"## <version>" section of CHANGELOG.md. Upload both files to a GitHub release
named v<version> (the printed gh command does it). Installed copies find
latest.json through .../releases/latest/download/latest.json, so publishing a
release is what offers the update; marking it a pre-release holds it back.
"""
import hashlib
import io
import json
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / 'scripts'
DIST = ROOT / 'dist'
STAMP = (2026, 1, 1, 0, 0, 0)        # fixed date inside the zip: same files, same zip

# The same rules the updater applies on the user's PC.
NAME_RE = re.compile(r'(strike_lines(_[a-z]+)?|StrikeLines - [A-Za-z ]+)\.py\Z')
VERSION_RE = re.compile(r'\d+(\.\d+){0,3}\Z')


class ReleaseError(Exception):
    pass


def updater_constant(scripts, name):
    text = (scripts / 'strike_lines_update.py').read_text(encoding='utf-8')
    m = re.search(r"^{0} = '([^']+)'".format(name), text, re.M)
    if not m:
        raise ReleaseError('no {0} in strike_lines_update.py'.format(name))
    return m.group(1)


def build(root, dist, extra=()):
    """Build the zip and latest.json from root into dist; return latest.json's
    content. extra: (name, bytes) pairs added to the zip as they are."""
    scripts_dir = root / 'scripts'
    text = (scripts_dir / 'strike_lines.py').read_text(encoding='utf-8')
    m = re.search(r"^__version__ = '([0-9.]+)'", text, re.M)
    if not m or not VERSION_RE.match(m.group(1)):
        raise ReleaseError('no valid __version__ in scripts/strike_lines.py')
    version = m.group(1)

    changelog = (root / 'CHANGELOG.md').read_text(encoding='utf-8')
    m = re.search(r'^## {0}\b[^\n]*\n(.*?)(?=^## |\Z)'.format(re.escape(version)),
                  changelog, re.M | re.S)
    if not m or not m.group(1).strip():
        raise ReleaseError('CHANGELOG.md has no "## {0}" section with notes'.format(version))
    notes = m.group(1).strip()

    scripts = sorted(p for p in scripts_dir.iterdir() if p.is_file() and p.suffix == '.py')
    bad = [p.name for p in scripts if not NAME_RE.match(p.name)]
    if bad:
        raise ReleaseError('the updater would skip these names: {0}'.format(', '.join(bad)))

    dist.mkdir(parents=True, exist_ok=True)
    zip_name = 'StrikeLines-{0}.zip'.format(version)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for path in scripts:
            zf.writestr(zipfile.ZipInfo('scripts/' + path.name, STAMP), path.read_bytes(),
                        zipfile.ZIP_DEFLATED)
        for name in ('README.md', 'LICENSE', 'CHANGELOG.md'):
            zf.writestr(zipfile.ZipInfo(name, STAMP), (root / name).read_bytes(),
                        zipfile.ZIP_DEFLATED)
        for name, body in extra:
            zf.writestr(zipfile.ZipInfo(name, STAMP), body, zipfile.ZIP_DEFLATED)
    data = buf.getvalue()
    (dist / zip_name).write_bytes(data)

    prefix = updater_constant(scripts_dir, 'DOWNLOAD_PREFIX')
    page = prefix.replace('/releases/download/', '/releases/tag/') + 'v' + version
    manifest = {
        'version': version,
        'notes': notes[:600],
        'zip': {'url': '{0}v{1}/{2}'.format(prefix, version, zip_name),
                'sha256': hashlib.sha256(data).hexdigest(),
                'size': len(data)},
        'page': page,
    }
    (dist / 'latest.json').write_text(json.dumps(manifest, indent=1), encoding='utf-8')
    (dist / 'notes.md').write_text(notes + '\n', encoding='utf-8')
    return manifest


def main():
    try:
        manifest = build(ROOT, DIST)
    except ReleaseError as exc:
        sys.exit(str(exc))
    version = manifest['version']
    zip_name = 'StrikeLines-{0}.zip'.format(version)
    print('built', DIST / zip_name, manifest['zip']['size'], 'bytes')
    print('built', DIST / 'latest.json')
    print()
    print('Publish (from {0}):'.format(ROOT))
    print('  gh release create v{0} dist/{1} dist/latest.json --title "StrikeLines {0}" '
          '--notes-file dist/notes.md'.format(version, zip_name))


if __name__ == '__main__':
    main()
