"""Portable ACE orchestration. Requires Python 3.9+ and ibmint on the runner PATH."""
import base64
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import ssl
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
import zipfile

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / '.env'
DIST = ROOT / 'dist'


def parse_env_content(content):
    """Parse .env formatted text into a configuration dictionary."""
    cfg = {}
    for raw in content.lstrip('\ufeff').splitlines():
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        key, sep, value = line.partition('=')
        if not sep or not key.strip():
            raise ValueError('Invalid .env line (expected KEY=value)')
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        cfg[key.strip()] = value
    return cfg


def get_config():
    """Load configuration from ACE_ENV_CONTENT secret or fallback .env file."""
    env_content = os.environ.get('ACE_ENV_CONTENT', '')
    if env_content.strip():
        cfg = parse_env_content(env_content)
    elif ENV_FILE.is_file():
        cfg = parse_env_content(ENV_FILE.read_text(encoding='utf-8-sig'))
    else:
        raise ValueError('Missing configuration: set ACE_ENV_CONTENT secret or provide a .env file')

    required = ['APP_NAME', 'ACE_PROJECT', 'ACE_SOURCE_DIR', 'BAR_NAME', 'ACE_SERVER', 'ACE_ADMIN_BASE_URL']
    if not cfg.get('ACE_BROKER_FILE'):
        required.append('ACE_NODE')
    missing = [key for key in required if not cfg.get(key)]
    if missing:
        raise ValueError('Missing required .env keys: ' + ', '.join(missing))
    if not cfg['BAR_NAME'].endswith('.bar') or Path(cfg['BAR_NAME']).name != cfg['BAR_NAME']:
        raise ValueError('BAR_NAME must be a filename ending in .bar')
    return cfg


def resolve_ibmint(cfg, env=None):
    """Resolve the ibmint executable cross-platform (handles Windows .exe/.cmd/.bat)."""
    executable = cfg.get('IBMINT') or 'ibmint'
    path_env = env.get('PATH') if env else None
    resolved = shutil.which(executable, path=path_env)
    if not resolved:
        raise FileNotFoundError(
            f'ibmint executable not found: {executable}. '
            'Ensure IBM ACE command environment (e.g. mqsiprofile) is loaded on PATH or set ACE_PROFILE.'
        )
    return resolved


def find_ace_profile(cfg, env):
    """Return mqsiprofile path from ACE_PROFILE or alongside ibmint, if present."""
    if cfg.get('ACE_PROFILE'):
        profile = Path(cfg['ACE_PROFILE'])
        if not profile.is_file():
            raise FileNotFoundError(f'ACE_PROFILE script not found: {profile}')
        return profile
    executable = cfg.get('IBMINT') or 'ibmint'
    resolved = shutil.which(executable, path=env.get('PATH'))
    if not resolved:
        return None
    profile_name = 'mqsiprofile.cmd' if os.name == 'nt' else 'mqsiprofile'
    candidate = Path(resolved).resolve().parent / profile_name
    return candidate if candidate.is_file() else None


def load_ace_env(cfg):
    """Ensure IBM ACE environment variables (mqsiprofile) are loaded before running ibmint."""
    env = dict(os.environ)
    if env.get('MQSI_FILEPATH'):
        return env
    profile = find_ace_profile(cfg, env)
    if not profile:
        return env

    py_snippet = 'import json,os;print(json.dumps(dict(os.environ)))'
    if os.name == 'nt':
        q = '"'
        cmd = f'cmd /s /c {q}call {q}{profile}{q} >nul 2>&1 && {q}{sys.executable}{q} -c {q}{py_snippet}{q}{q}'
    else:
        cmd = ['/bin/sh', '-c', f'. {shlex.quote(str(profile))} >/dev/null 2>&1 && {shlex.quote(sys.executable)} -c {shlex.quote(py_snippet)}']
    result = subprocess.run(cmd, env=env, capture_output=True, text=True, check=True)
    loaded = json.loads(result.stdout)
    return {str(k): str(v) for k, v in loaded.items()}


def run_ibmint(cfg, args):
    """Run ibmint with the ACE command environment initialized."""
    env = load_ace_env(cfg)
    ibmint_bin = resolve_ibmint(cfg, env)
    subprocess.run([ibmint_bin, *args], env=env, check=True)


def bar_path(cfg):
    return DIST / cfg['BAR_NAME']


def package():
    cfg = get_config()
    source = (ROOT / cfg['ACE_SOURCE_DIR']).resolve()
    if not source.is_dir():
        raise ValueError(f'ACE source directory not found: {source}')
    projects = [p.strip() for p in cfg['ACE_PROJECT'].split(',') if p.strip()]
    if not projects:
        raise ValueError('ACE_PROJECT must specify at least one project')
    DIST.mkdir(exist_ok=True)
    target = bar_path(cfg)
    target.unlink(missing_ok=True)
    cmd = ['package', '--input-path', str(source), '--output-bar-file', str(target)]
    for project in projects:
        cmd += ['--project', project]
    print('Packaging ACE project(s):', ', '.join(projects))
    run_ibmint(cfg, cmd)
    if not target.is_file() or target.stat().st_size == 0:
        raise RuntimeError('ibmint did not produce a non-empty BAR file')
    if not zipfile.is_zipfile(target):
        raise RuntimeError('Produced BAR file is not a valid ZIP archive')
    print('BAR packaged:', target)


def sha256_file(path):
    hasher = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(65536), b''):
            hasher.update(chunk)
    return hasher.hexdigest()


def archive():
    cfg = get_config()
    target = bar_path(cfg)
    if not target.is_file():
        raise FileNotFoundError(target)
    digest = sha256_file(target)
    (DIST / (cfg['BAR_NAME'] + '.sha256')).write_text(f'{digest}  {cfg["BAR_NAME"]}\n', encoding='utf-8')
    metadata = {'application': cfg['APP_NAME'], 'project': cfg['ACE_PROJECT'],
                'branch': os.environ.get('GITHUB_REF_NAME', 'local'),
                'commit': os.environ.get('GITHUB_SHA', 'local'),
                'sha256': digest, 'bar_file': cfg['BAR_NAME']}
    (DIST / 'manifest.json').write_text(json.dumps(metadata, indent=2), encoding='utf-8')
    print('Archive manifest generated, SHA256:', digest)

def verify_bar_checksum(cfg):
    target = bar_path(cfg)

    checksum_file = DIST / (cfg['BAR_NAME'] + '.sha256')

    if not target.is_file():
        raise FileNotFoundError(target)

    if not checksum_file.is_file():
        raise FileNotFoundError(checksum_file)

    expected_hash = checksum_file.read_text(
        encoding='utf-8'
    ).split()[0]

    actual_hash = sha256_file(target)

    if expected_hash != actual_hash:
        raise RuntimeError(
            "BAR checksum mismatch! Deployment aborted."
        )

    print("BAR integrity verified successfully")

def deploy():
    cfg = get_config()
    verify_bar_checksum(cfg)
    target = bar_path(cfg)
    if not target.is_file():
        raise FileNotFoundError(target)
    cmd = ['deploy', '--input-bar-file', str(target)]
    if cfg.get('ACE_BROKER_FILE'):
        broker = Path(cfg['ACE_BROKER_FILE'])
        if not broker.is_file():
            raise FileNotFoundError(f'Broker file missing: {broker}')
        cmd += ['--integration-node-file', str(broker), '--output-server', cfg['ACE_SERVER']]
        print('Deploying via broker file to server:', cfg['ACE_SERVER'])
    else:
        cmd += ['--output-node', cfg['ACE_NODE'], '--output-server', cfg['ACE_SERVER']]
        print('Deploying to integration node:', cfg['ACE_NODE'], 'server:', cfg['ACE_SERVER'])
    run_ibmint(cfg, cmd)
    print('ibmint deploy exited successfully')


def verification_url(cfg):
    base = cfg['ACE_ADMIN_BASE_URL'].rstrip('/')
    if not base.startswith(('https://', 'http://')):
        raise ValueError('ACE_ADMIN_BASE_URL must begin with http:// or https://')
    server = quote(cfg['ACE_SERVER'], safe='')
    return f'{base}/apiv2/servers/{server}/applications?depth=2'


def check_response(data, application):
    """Accept only an exact, running application from ACE API children."""
    if not isinstance(data, dict) or not isinstance(data.get('children'), list):
        return False
    for item in data['children']:
        if item.get('name') == application:
            active = item.get('active', {})
            return active.get('isRunning') is True or active.get('state') == 'started'
    return False


def verify():
    cfg = get_config()
    url = verification_url(cfg)
    context = None
    if url.startswith('https://'):
        # TLS verification is temporarily disabled for HTTPS admin endpoints.
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    headers = {'Accept': 'application/json'}
    if cfg.get('ACE_ADMIN_TOKEN'):
        headers['Authorization'] = 'Bearer ' + cfg['ACE_ADMIN_TOKEN']
    elif cfg.get('ACE_ADMIN_USERNAME'):
        value = f'{cfg["ACE_ADMIN_USERNAME"]}:{cfg.get("ACE_ADMIN_PASSWORD", "")}'
        headers['Authorization'] = 'Basic ' + base64.b64encode(value.encode()).decode()
    attempts = int(cfg.get('ACE_VERIFY_ATTEMPTS') or 5)
    delay = float(cfg.get('ACE_VERIFY_DELAY_SECONDS') or 3)
    if not (1 <= attempts <= 30 and 0 <= delay <= 60):
        raise ValueError('Invalid retry settings')
    for attempt in range(attempts):
        try:
            with urlopen(Request(url, headers=headers), timeout=15, context=context) as response:
                data = json.load(response)
            if check_response(data, cfg['APP_NAME']):
                print('Verified running application:', cfg['APP_NAME'])
                return
            print(f'Verification attempt {attempt + 1}: application not running or absent')
        except (HTTPError, URLError, TimeoutError, ValueError, OSError) as exc:
            print(f'Verification attempt {attempt + 1}: {type(exc).__name__}')
        if attempt + 1 < attempts:
            time.sleep(delay)
    raise RuntimeError('ACE administration API could not confirm running application')


if __name__ == '__main__':
    commands = {'package': package, 'archive': archive, 'deploy': deploy, 'verify': verify}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        sys.exit('Usage: python scripts/ace_pipeline.py ' + '|'.join(commands))
    try:
        commands[sys.argv[1]]()
    except Exception as exc:
        sys.exit(f'ERROR: {type(exc).__name__}: {exc}')
