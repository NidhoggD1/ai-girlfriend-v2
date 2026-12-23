"""Build a role pack from local clips and a role.json manifest."""
import argparse
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument('--pack', required=True, type=Path, help='folder containing role.json and its local video files')
parser.add_argument('--output', type=Path, default=ROOT/'runtime/role-pack')
args = parser.parse_args()
out = args.output
out.mkdir(parents=True, exist_ok=True)
states = ('idle', 'listen', 'speak')
manifest = {'version': 1, 'clips': {}}
folder=args.pack.resolve()
spec=json.loads((folder/'role.json').read_text(encoding='utf-8-sig'))
if spec.get('version') != 1 or not spec.get('clips',{}).get('idle'):
    parser.error('role.json requires version 1 and clips.idle')
manifest['name']=str(spec.get('name','自定义角色'))
imports=[]
for state in states:
    name=spec['clips'].get(state)
    if not name: continue
    src=(folder/name).resolve()
    if not src.is_relative_to(folder) or not src.is_file() or src.suffix.lower() not in ('.mp4','.webm'):
        parser.error(f'Invalid local video: {state}')
    dst=out/(state+src.suffix.lower())
    imports.append((src,dst))
    manifest['clips'][state]=dst.name
for src,dst in imports:
    if src != dst: shutil.copyfile(src,dst)
page=(ROOT/'app/ui/static/role-stage.html').read_text(encoding='utf-8-sig')
# Local preview embeds manifest because file:// pages cannot fetch JSON.
safe=json.dumps(manifest,ensure_ascii=True).replace('<',r'\u003c')
(out/'index.html').write_text(page.replace('/*EMBED*/null',safe),encoding='utf-8')
(out/'role.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
print(out/'index.html')
