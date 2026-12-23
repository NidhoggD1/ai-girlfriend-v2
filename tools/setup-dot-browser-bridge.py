"""Prepare local-only browser pairing; no account credentials are read."""
import json
from pathlib import Path
import secrets
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app/dsh-bridge'))
from memory import read_json, write_json

path = ROOT / 'app/config/dot.local.json'
config = read_json(path)
if config and config.get('mode') != 'browser':
    raise SystemExit('Existing relay configuration preserved; select browser mode manually first.')
config.update(mode='browser', browser_token=config.get('browser_token') or secrets.token_urlsafe(32))
write_json(path, config)
pairing = ROOT / 'runtime/dot-browser-pairing.json'
write_json(pairing, {'baseUrl': 'http://127.0.0.1:8790', 'token': config['browser_token']})
print('Pairing file created at: ' + str(pairing))
print('Import it in the unpacked extension. No tokens are printed. Restart the source launcher if needed.')
