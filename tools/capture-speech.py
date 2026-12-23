"""Start/stop an explicitly consented local test capture; never enables at boot."""
import argparse,json,time,uuid
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'runtime/speech-capture'
def main():
    p=argparse.ArgumentParser();p.add_argument('action',choices=['start','stop','status']);args=p.parse_args()
    BASE.mkdir(parents=True,exist_ok=True);path=BASE/'session.json'
    if args.action=='start':
        existing=json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
        if existing.get('enabled') and time.time()<existing.get('expires',0):
            raise SystemExit('Capture already active; stop it before starting a new session.')
        now=time.time();data={'id':uuid.uuid4().hex,'enabled':True,'started':now,'expires':now+900,'limit':6}
        directory=BASE/data['id'];directory.mkdir()
        if (BASE/'planned-phrases.json').is_file():
            (directory/'planned-phrases.json').write_bytes((BASE/'planned-phrases.json').read_bytes())
        path.write_text(json.dumps(data,indent=2),encoding='utf-8')
    else:
        data=json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
        if args.action=='stop':
            data['enabled']=False;path.write_text(json.dumps(data,indent=2),encoding='utf-8')
    count=len(list((BASE/data.get('id','missing')).glob('*.wav')))
    print(json.dumps({'enabled':bool(data.get('enabled') and time.time()<data.get('expires',0) and count<data.get('limit',0)),
                      'saved':count,'limit':data.get('limit',0),'expires':data.get('expires'),
                      'directory':str(BASE/data.get('id',''))},ensure_ascii=True))
if __name__=='__main__':main()
