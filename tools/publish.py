"""Publish a StrikeLines release on GitHub with one command.

    python tools/publish.py              check everything and list the steps (nothing is published)
    python tools/publish.py --go         publish: repository (first time), push, tag, release, then
                                         download latest.json and the zip the way installed copies do
    python tools/publish.py --no-tests   skip the Notepad++ test runs (they take a few minutes)

Sign in once first, as the account named in the update URL:
    gh auth login -h github.com -w

The owner and repository come from MANIFEST_URL in scripts/strike_lines_update.py,
the address every installed copy checks, so the two cannot drift apart. Every step
looks at what is already there first, so running it again after a failure is safe.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
import make_release  # noqa: E402

DIST = ROOT / 'dist'
REMOTE = 'github'
BRANCH = 'main'
DESCRIPTION = ('Strike lines through in Notepad++: click the column beside a line. '
               'A Python Script add-on with update notices.')
TOPICS = ('notepad-plus-plus', 'notepadplusplus', 'notepad-plus-plus-plugin', 'npp-plugin',
          'pythonscript', 'strikethrough', 'checklist', 'todo-list')
TESTS = ('tests/test_unsaved.py', 'tests/test_update.py', 'tests/test_selection.py')
NOREPLY = '@users.noreply.github.com'
# git talks to GitHub with the gh sign-in, for this command only (global git settings stay as they are)
GIT_GH = ['git', '-c', 'credential.helper=', '-c', 'credential.helper=!gh auth git-credential']


def run(cmd, timeout=120):
    env = dict(os.environ, GIT_TERMINAL_PROMPT='0', GH_PROMPT_DISABLED='1')
    return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding='utf-8',
                          errors='replace', timeout=timeout, env=env)


def out(cmd):
    p = run(cmd)
    return p.stdout.strip() if p.returncode == 0 else None


def vtuple(text):
    return tuple(int(x) for x in text.lstrip('v').split('.'))


class Report(object):
    def __init__(self):
        self.failed = 0

    def __call__(self, ok, label, fix=''):
        mark = {True: 'ok  ', False: 'FAIL', None: 'note'}[ok]
        print('{0}  {1}'.format(mark, label))
        if fix and ok is not True:
            print('        -> ' + fix)
        if ok is False:
            self.failed += 1
        return ok


def owner_repo():
    url = make_release.updater_constant(ROOT / 'scripts', 'MANIFEST_URL')
    m = re.match(r'https://github\.com/([^/]+)/([^/]+)/releases/latest/download/latest\.json\Z', url)
    if not m:
        raise SystemExit('MANIFEST_URL is not a GitHub releases address: ' + url)
    return m.group(1), m.group(2), url


def check_account(rep, owner):
    if out(['gh', '--version']) is None:
        rep(False, 'GitHub CLI (gh) is installed', 'install it: winget install GitHub.cli')
        return False
    p = run(['gh', 'api', 'user'])
    if p.returncode:
        rep(False, 'signed in to GitHub', 'gh auth login -h github.com -w   (as {0})'.format(owner))
        return False
    user = json.loads(p.stdout)
    if not rep(user.get('login') == owner, 'signed in as {0}'.format(user.get('login')),
               'the update address names {0}: gh auth switch, or gh auth login as {0}'.format(owner)):
        return False
    if user.get('two_factor_authentication') is False:
        rep(None, 'two-factor sign-in is off',
            'GitHub asks it of people who publish code: Settings > Password and authentication')
    return True


def check_folder(rep, owner):
    rep(out(['git', 'rev-parse', '--abbrev-ref', 'HEAD']) == BRANCH, 'on branch ' + BRANCH,
        'git switch ' + BRANCH)
    dirty = [line for line in run(['git', 'status', '--porcelain']).stdout.splitlines() if line.strip()]
    rep(not dirty, 'every change is committed',
        'commit or remove: ' + ', '.join(line[3:] for line in dirty[:8]))
    emails = set((out(['git', 'log', '--format=%ae%n%ce']) or '').split())
    emails.add(out(['git', 'config', 'user.email']) or '(none)')
    public = sorted(e for e in emails if not e.endswith(NOREPLY))
    rep(not public, 'commits and tags carry only a private {0} address'.format(NOREPLY),
        'these would become public: {0}. Set user.email to your GitHub noreply address '
        '(Settings > Emails) and rewrite the commits before the first push'.format(', '.join(public)))
    others = sorted(e for e in emails if e.endswith(NOREPLY)
                    and not re.match(r'(\d+\+)?{0}{1}\Z'.format(re.escape(owner), re.escape(NOREPLY)), e))
    if others:
        rep(None, 'some commits name another account: ' + ', '.join(others))
    readme = (ROOT / 'README.md').read_text(encoding='utf-8')
    for pic in re.findall(r'!\[[^\]]*\]\(([^)\s]+)', readme):
        if '://' in pic:
            continue
        tracked = run(['git', 'ls-files', '--error-unmatch', pic]).returncode == 0
        rep(tracked, 'README picture {0} is committed'.format(pic), 'git add ' + pic)
    rep(run(['git', 'ls-files', '--error-unmatch', 'LICENSE']).returncode == 0, 'LICENSE is committed')


def check_github(rep, slug, tag, version, signed_in):
    """What is on GitHub already: (repository exists, remote url or None)."""
    want = 'https://github.com/{0}'.format(slug)
    remote = out(['git', 'remote', 'get-url', REMOTE])
    if remote is not None:
        rep(remote.rstrip('/').removesuffix('.git') == want,
            'remote "{0}" is {1}'.format(REMOTE, remote), 'git remote set-url {0} {1}.git'.format(REMOTE, want))
    if not signed_in:
        rep(None, 'GitHub repository and releases not checked (not signed in)')
        return None, remote
    p = run(['gh', 'repo', 'view', slug, '--json', 'visibility'])
    exists = p.returncode == 0
    if not exists:
        rep(None, '{0} does not exist yet; --go makes it, public'.format(slug))
        return False, remote
    rep(json.loads(p.stdout)['visibility'] == 'PUBLIC', '{0} is public'.format(slug),
        'installed copies cannot download from a private repository: '
        'gh repo edit {0} --visibility public --accept-visibility-change-consequences'.format(slug))
    p = run(['gh', 'release', 'view', tag, '--repo', slug, '--json', 'isDraft'])
    if p.returncode == 0:
        draft = json.loads(p.stdout)['isDraft']
        rep(False, 'release {0} is not on GitHub yet'.format(tag),
            'a draft {0} is left from an interrupted run: gh release delete {0} --repo {1} --yes'.format(tag, slug)
            if draft else 'already published: raise __version__ and add a CHANGELOG section')
    latest = out(['gh', 'release', 'view', '--repo', slug, '--json', 'tagName', '--jq', '.tagName'])
    if latest:
        rep(vtuple(version) > vtuple(latest), '{0} is newer than the latest release {1}'.format(tag, latest),
            'installed copies only take a higher version')
    remote_head = (out(GIT_GH + ['ls-remote', want + '.git', 'refs/heads/' + BRANCH]) or '').split()
    if remote_head:
        ahead = run(['git', 'merge-base', '--is-ancestor', remote_head[0], 'HEAD']).returncode == 0
        rep(ahead, 'GitHub has no commits this folder lacks',
            'git fetch {0} && git merge {0}/{1}, then run this again'.format(REMOTE, BRANCH))
    return True, remote


def run_tests(rep):
    for test in TESTS:
        print('       running {0} (a throwaway Notepad++ opens on the second monitor) ...'.format(test))
        p = run([sys.executable, test], timeout=1800)
        tail = (p.stdout + p.stderr).strip().splitlines()[-3:]
        rep(p.returncode == 0, '{0}: {1}'.format(test, tail[-1] if tail else 'no output'),
            '\n           '.join(tail))


def plan(slug, exists, remote, tag, version, zip_path):
    url = 'https://github.com/{0}.git'.format(slug)
    steps = []
    if not exists:
        steps.append(('make the public repository', ['gh', 'repo', 'create', slug, '--public',
                                                    '--description', DESCRIPTION, '--disable-wiki']))
    if remote is None:
        steps.append(('add the remote "{0}"'.format(REMOTE), ['git', 'remote', 'add', REMOTE, url]))
    head = out(['git', 'rev-parse', 'HEAD'])
    tagged = out(['git', 'rev-parse', tag + '^{commit}'])
    if tagged is None:
        steps.append(('tag this commit ' + tag, ['git', 'tag', '-a', tag, '-m', 'StrikeLines ' + version]))
    elif tagged != head:
        raise SystemExit('the local tag {0} points at another commit; delete it (git tag -d {0}) '
                         'or check out that commit'.format(tag))
    steps.append(('push {0} and {1}'.format(BRANCH, tag),
                  GIT_GH + ['push', REMOTE, BRANCH, 'refs/tags/' + tag]))
    edit = ['gh', 'repo', 'edit', slug, '--description', DESCRIPTION, '--enable-issues',
            '--enable-discussions', '--enable-wiki=false']
    for topic in TOPICS:
        edit += ['--add-topic', topic]
    steps.append(('description, topics, issues and discussions', edit))
    steps.append(('create the release ' + tag,
                  ['gh', 'release', 'create', tag, str(zip_path), str(DIST / 'latest.json'),
                   '--repo', slug, '--title', 'StrikeLines ' + version,
                   '--notes-file', str(DIST / 'notes.md'), '--verify-tag', '--latest']))
    if out(['git', 'remote', 'get-url', 'local']) is not None:
        steps.append(('keep the tag in the local backup too', ['git', 'push', 'local', 'refs/tags/' + tag]))
    return steps


def verify_like_a_user(manifest_url, manifest):
    """Fetch latest.json and the zip as installed copies do, and compare them."""
    s = requests.Session()
    s.headers['User-Agent'] = 'StrikeLines/' + manifest['version']
    got = None
    for _ in range(12):                                   # the download address can lag a few seconds
        r = s.get(manifest_url, timeout=30)
        if r.ok:
            try:
                got = r.json()
            except ValueError:
                got = None
            if got == manifest:
                break
        time.sleep(5)
    if got != manifest:
        return 'latest.json from GitHub is not the one built here'
    r = s.get(manifest['zip']['url'], timeout=120)
    if not r.ok:
        return 'the zip did not download: HTTP {0}'.format(r.status_code)
    if len(r.content) != manifest['zip']['size'] or \
            hashlib.sha256(r.content).hexdigest() != manifest['zip']['sha256']:
        return 'the downloaded zip does not match latest.json'
    return None


def forum_post(owner, repo, tag, version):
    home = 'https://github.com/{0}/{1}'.format(owner, repo)
    text = """StrikeLines {version}: strikethrough & checklist column for Notepad++ (click a line to strike it)

StrikeLines adds a narrow column left of the text. Click it beside a line to strike the line through; click again to clear it. Select several lines (a block, Ctrl pieces or an Alt column) and one click toggles them all. I use it for to-do lists, checklists and notes, to see what is done without deleting it.

![StrikeLines](https://raw.githubusercontent.com/{owner}/{repo}/{tag}/docs/strikelines-demo.gif)

- Strikes are kept per file and come back after a restart, also for unsaved edits and "new 1" tabs.
- They stay on their lines when lines are added or removed above them.
- It is a script for the Python Script plugin (Plugins Admin > Python Script), Notepad++ 8.3 or newer. Tested on 64-bit Notepad++ 8.9.9; reports from 32-bit and ARM64 are welcome.
- It says when a new version is out: at most once a day, one request to github.com, and it can be turned off.

Install: {home}#install
Download: {home}/releases/tag/{tag}
Source and issues: {home} (MIT)

**Coming in 2.0: a native plugin for Plugins Admin.** I am porting StrikeLines to C++ so it can be installed from Plugins Admin with no Python Script needed, and your strikes carry over. What would you like in it? Reply here or open an issue: {home}/issues

Clashes with other plugins that use the margins are especially useful to hear about.
""".format(version=version, owner=owner, repo=repo, tag=tag, home=home)
    path = DIST / 'forum_post.md'
    path.write_text(text, encoding='utf-8')
    return path


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--go', action='store_true', help='publish (without it, only check and list the steps)')
    ap.add_argument('--no-tests', action='store_true', help='skip the Notepad++ test runs')
    args = ap.parse_args(argv)
    owner, repo, manifest_url = owner_repo()
    slug = '{0}/{1}'.format(owner, repo)
    rep = Report()
    print('StrikeLines release for {0}\n'.format(slug))
    signed_in = check_account(rep, owner)
    check_folder(rep, owner)
    try:
        manifest = make_release.build(ROOT, DIST)
    except make_release.ReleaseError as exc:
        rep(False, 'release files build', str(exc))
        return 1
    version = manifest['version']
    tag = 'v' + version
    zip_path = DIST / 'StrikeLines-{0}.zip'.format(version)
    rep(True, 'built {0} ({1} bytes) and latest.json'.format(zip_path.name, manifest['zip']['size']))
    exists, remote = check_github(rep, slug, tag, version, signed_in)
    if args.no_tests:
        rep(None, 'tests skipped (--no-tests)')
    else:
        run_tests(rep)
    post = forum_post(owner, repo, tag, version)
    steps = plan(slug, exists, remote, tag, version, zip_path)
    print('\nSteps:')
    for i, (label, cmd) in enumerate(steps, 1):
        print('  {0}. {1}\n       {2}'.format(i, label, subprocess.list2cmdline(cmd)))
    print('  {0}. download latest.json and the zip from {1} and compare'.format(len(steps) + 1, manifest_url))
    if rep.failed:
        print('\n{0} check(s) failed; nothing was published.'.format(rep.failed))
        return 1
    if not args.go:
        print('\nReady. Run again with --go to publish.')
        return 0
    print()
    for i, (label, cmd) in enumerate(steps, 1):
        p = run(cmd, timeout=600)
        if p.returncode:
            print('step {0} failed: {1}\n{2}'.format(i, label, (p.stderr or p.stdout).strip()))
            print('Fix that and run this again; the steps already done are skipped.')
            return 2
        print('done  {0}'.format(label))
    problem = verify_like_a_user(manifest_url, manifest)
    if problem:
        print('FAIL  ' + problem)
        return 2
    print('done  installed copies will find {0} at {1}'.format(version, manifest_url))
    print('\nPublished: https://github.com/{0}/releases/tag/{1}'.format(slug, tag))
    print('Next, by hand:')
    print('  - Settings > General > Social preview: upload docs/strikelines.png')
    print('  - post {0} on the Notepad++ Community forum'.format(post))
    return 0


if __name__ == '__main__':
    sys.exit(main())
