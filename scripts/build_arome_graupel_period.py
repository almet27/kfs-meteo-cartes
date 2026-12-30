#!/usr/bin/env python3
"""Compact native ARÔME preceding-hour graupel risk clusters from KFS phase map."""
import argparse, concurrent.futures, datetime as dt, json, os, re, subprocess, tempfile
from pathlib import Path
import numpy as np
from PIL import Image
BASE='https://kfs-meteo.fr/api/arome-phase/'
OUT=Path('forecast-maps/france/hourly-web/arome-graupel-period.json')
def get(url,path):
    subprocess.run(['curl','-fsSL','--retry','2','--max-time','35',url,'-o',str(path)],check=True)
def main():
    p=argparse.ArgumentParser();p.add_argument('--out',type=Path,default=OUT);p.add_argument('--cache',type=Path);args=p.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        cache=Path(temp); mf=cache/'manifest.json';get(BASE+'manifest.json',mf);m=json.loads(mf.read_text())
        if m['model']!='arome' or m['interval_hours']!=1 or m['unit']!='mm' or m['resolution_degrees']!=.01 or m['bounds']!=[-6,10,41,52]:raise ValueError('bad manifest')
        run=dt.datetime.fromisoformat(m['run_utc']);now=dt.datetime.now(dt.timezone.utc)
        if not dt.timedelta(0)<=now-run<=dt.timedelta(hours=18):raise ValueError('stale run')
        if args.out.exists():
            old=json.loads(args.out.read_text())
            if old.get('run_utc')==m['run_utc'] and all('rain' in f for f in old.get('frames',[])):print('same run, keep');return
        colors={int(c[1:],16):float(v) for c,v in zip(m['colors']['graupel'],m['levels'])}; raincolors={int(c[1:],16):float(v) for c,v in zip(m['colors']['rain'],m['levels']) if v>=4}
        def one(f):
            name=f['file']
            if not re.fullmatch(r'phase-(?:v2-)?[0-9]{10}-h[0-9]{2}\.png',name):raise ValueError(name)
            old=args.cache/('kfs533-'+name) if args.cache else None
            file=old if old and old.exists() else cache/name
            if not file.exists():get(BASE+name,file)
            a=np.asarray(Image.open(file).convert('RGBA'));h,w=a.shape[:2]
            if not(1598<=w<=1602 and 1098<=h<=1102):raise ValueError((w,h))
            rgb=a[:,:,0].astype(np.uint32)*65536+a[:,:,1].astype(np.uint32)*256+a[:,:,2].astype(np.uint32)
            def clusters(palette,step,threshold):
                ys,xs=np.where((a[:,:,3]>=200)&np.isin(rgb,list(palette)))
                bins={}
                for y,x in zip(ys,xs):
                    key=(int(x)//step,int(y)//step);v=palette[int(rgb[y,x])]
                    prev=bins.get(key)
                    if prev is None:bins[key]=[1,int(x),int(y),v]
                    else:
                        prev[0]+=1
                        if v>prev[3]:prev[1:]=[int(x),int(y),v]
                return [[round(-6+x*.01,2),round(52-y*.01,2),n,round(val,3)] for n,x,y,val in bins.values() if n>=threshold]
            return {'valid_utc':f['valid_utc'],'graupel':clusters(colors,18,2),'rain':clusters(raincolors,18,4)}
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:frames=list(pool.map(one,m['frames']))
        result={'schema':1,'model':'arome','provider':m['source'],'run_utc':m['run_utc'],'generated_utc':m['generated_utc'],'fetched_utc':now.isoformat(),'interval':'preceding-hour','frames':frames}
        args.out.parent.mkdir(parents=True,exist_ok=True);args.out.write_text(json.dumps(result,separators=(',',':'))+'\n')
        print('size',args.out.stat().st_size,'frames',len(frames))
        for f in frames:
            if f['valid_utc'].startswith('2026-12-31'):
                p=[c for c in f['graupel'] if -2<c[0]<1.9 and 48.2<c[1]<50]
                if p: print(f['valid_utc'],p)
if __name__=='__main__':main()
