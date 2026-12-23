"""Project overlay for the verified vendor API, not a vendor-code rewrite."""
import configparser
import io
import json
from pathlib import Path


def deployment_settings(root):
    path=Path(root)/'app/config/avatar.local.json'
    if not path.exists():return {'enabled':False,'engine':'official-wsl-rtx50'}
    value=json.loads(path.read_text(encoding='utf-8'))
    if (not isinstance(value,dict) or type(value.get('enabled')) is not bool
            or value.get('engine') not in {'official-wsl-rtx50','livetalking-musetalk15'} or set(value)-{'enabled','engine'}):
        raise ValueError('Invalid avatar.local.json; expected enabled:boolean and a known engine')
    return value


def loopback_overlay(original):
    config=configparser.ConfigParser(interpolation=None)
    config.read_string(original)
    for section in ('http_server','temp','result','log','digital'):
        if not config.has_section(section): raise ValueError('Unexpected avatar configuration layout')
    # Keep all paths in the mounted project-owned data tree. Never bind a
    # public/LAN interface or an unrelated host directory by default.
    for section, option in [('temp','temp_dir'),('result','result_dir'),('log','log_dir')]:
        value=config.get(section,option)
        if not value.startswith('/code/data/') or '..' in value.split('/'):
            raise ValueError('Unexpected vendor data path')
    config.set('http_server','server_ip','127.0.0.1')
    config.set('http_server','server_port','8383')
    config.set('digital','batch_size','1')
    if config.has_section('register'): config.set('register','enable','0')
    output=io.StringIO();config.write(output)
    return output.getvalue()
