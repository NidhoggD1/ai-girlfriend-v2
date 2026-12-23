"""Prepare an isolated config overlay; does not start WSL or execute the image."""
import ast
import hashlib
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'app'))
from avatar_config import loopback_overlay


def main():
    source=ROOT/'runtime/avatar-preflight/vendor-source'
    api=(source/'app_local.py.txt').read_text(encoding='utf-8')
    tree=ast.parse(api)
    routes=set()
    for node in ast.walk(tree):
        if isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute) and node.func.attr=='route':
            if node.args and isinstance(node.args[0],ast.Constant):routes.add(node.args[0].value)
    assert {'/easy/submit','/easy/query'}<=routes,'Vendor image does not expose expected task API'
    original=(source/'code__config__config.ini.txt').read_text(encoding='utf-8')
    out=ROOT/'runtime/avatar-config';out.mkdir(exist_ok=True)
    (out/'config.ini').write_text(loopback_overlay(original),encoding='utf-8')
    record={'vendor_api_source_sha256':hashlib.sha256(api.encode()).hexdigest(),
            'routes':sorted(routes),'requested_loopback_only':True,'render_batch_size':1,'registration_enabled':False,
            'runtime_adapter':'app/avatar_vendor_entry.py',
            'ini_alone_is_not_effective_for_compiled_config':True,
            'data_paths':'/code/data/{input,temp,result,log}; private project bind mounts required',
            'vendor_source_modified':False,'wsl_started':False,'renderer_started':False,
            'scope':'Static preparation only; does not claim installation, actual binding or rendering verification',
            'verification_tools':['tools/verify-wsl-lifecycle.py','tools/verify-avatar-live.py','tools/verify-avatar-ui-live.py']}
    (out/'preparation.json').write_text(json.dumps(record,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print('Vendor task routes verified statically; loopback/batch-1 offline config overlay prepared, not activated.')


if __name__=='__main__':main()
