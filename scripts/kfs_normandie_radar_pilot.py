"""Research-only KFS Normandie PAM/PAG mosaic. No live-site publication.
Compare source timestamps and provisional reflectivity geometry against same-cycle official ACRR.
Do not infer missing gates as dry. Marshall-Palmer conversion is an estimate, not QPE.
"""
import os,time,json,gzip,math,io,contextlib,pathlib,urllib.request,urllib.parse,urllib.error,concurrent.futures
from datetime import datetime,timezone,timedelta
from collections import Counter
import numpy as np
import pandas as pd
from pyproj import CRS,Transformer,Geod
from PIL import Image,ImageDraw
from kfs_mf_radar_hd import get as mosaic_get,parse as mosaic_parse,sample as mosaic_sample
BASE='https://public-api.meteofrance.fr/public/DPRadar/v1/'
DEC='https://raw.githubusercontent.com/theperk08/Meteo_France_Radars/a89383b435b26625909a70a16f7be5b75ce54ba5/'
ROOT=pathlib.Path('normandie-radar-pilot');ROOT.mkdir(exist_ok=True)
STATIONS={'45':'Falaise','51':'Trappes','40':'Abbeville','36':'Noyal'}
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None
def api(path,limit=20_000_000):
    url=urllib.parse.urljoin(BASE,path);p=urllib.parse.urlparse(url)
    if p.scheme!='https' or p.hostname!='public-api.meteofrance.fr' or '/DPRadar/' not in p.path:raise ValueError('unexpected upstream')
    req=urllib.request.Request(url,headers={'apikey':os.environ['METEOFRANCE_API_KEY'],'User-Agent':'KFS-Normandie-Radar-Pilot'})
    with urllib.request.build_opener(NoRedirect()).open(req,timeout=12) as r:b=r.read(limit+1)
    if len(b)>limit:raise ValueError('payload too large')
    return b
def stamp(s):return datetime.fromisoformat(s.replace('Z','+00:00'))
def utc():return datetime.now(timezone.utc)
def catalog(station,kind):
    d=json.loads(api(f'stations/{station}/observations/{kind}',1_000_000))
    rows=[]
    for l in d.get('links',[]):
        if not l.get('rel','').endswith('/data') or '/produit' not in l.get('href','') or not l.get('validity_time'):continue
        u=l['href'];q=urllib.parse.parse_qs(urllib.parse.urlparse(u).query);s=q.get('tour_antenne',[''])[0]
        if len(s)!=1 or s not in 'ABCDEFGH':continue
        t=stamp(l['validity_time'])
        if -120<=(utc()-t).total_seconds()<=1500:rows.append((t,s,u))
    return sorted(rows,reverse=True)
def national_catalog():
    d=json.loads(api('mosaiques/METROPOLE/observations/LAME_D_EAU',1_000_000))
    rows=[stamp(l['validity_time']) for l in d.get('links',[]) if l.get('validity_time') and urllib.parse.parse_qs(urllib.parse.urlparse(l.get('href','')).query).get('maille')==['500']]
    return max(rows) if rows else None
def raw_get(row,st,kind):
    t,s,u=row;b=api(u)
    if b[:2]==b'\x1f\x8b':b=gzip.decompress(b)
    if not b.startswith(b'BUFR') or len(b)>30_000_000:raise ValueError('invalid BUFR')
    file=f'{st}-{kind}-{s}-{t:%Y%m%d%H%M}.bufr';(ROOT/file).write_bytes(b)
    return dict(station=st,name=STATIONS[st],kind=kind,sweep=s,catalog_time=t.isoformat(),file=file,download_utc=utc().isoformat())
def dl_decoder(path):
    with urllib.request.urlopen(DEC+path,timeout=25) as r:return r.read()
def decoder_setup():
    tables=ROOT/'tables';tables.mkdir(exist_ok=True)
    names=[f'bufrtab{k}_{v}.csv' for k in ('b','d') for v in (11,13,16)]+[f'localtab{k}_85_{v}.csv' for k in ('b','d') for v in (12,14,20)]
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        for name,raw in zip(names,ex.map(lambda n:dl_decoder('tables/'+n),names)):(tables/name).write_bytes(raw)
    notebook=json.loads(dl_decoder('MeteoFrance_Bufr_Decoder.ipynb'))
    return tables,notebook
def decode(rec,tables,notebook):
    ns={'os':os,'gzip':gzip,'math':math,'np':np,'pd':pd}
    for idx in (5,6,7,8,9,10,11):exec(''.join(notebook['cells'][idx]['source']),ns)
    ns.update(DIR_PATH=str(ROOT),FILE_NAME=rec['file'],DIR_PATH_TABLE=str(tables),FIC_TAB_B='bufrtabb_{master}.csv',FIC_TAB_D='bufrtabd_{master}.csv',FIC_LOCAL_TAB_B='localtabb_{center}_{local}.csv',FIC_LOCAL_TAB_D='localtabd_{center}_{local}.csv',affiche_descriptors=False)
    orig=ns['descri']
    def checked(desc,affiche):
        result=orig(desc,affiche)
        if result=='UNKNOWN':raise ValueError('unknown BUFR descriptor '+str(desc))
        return result
    ns['descri']=checked
    # The first BUFR message is reflectivity in known PAG/PAM format. Parse
    # just that message; a distinct field is never interpreted as rain.
    out=io.StringIO()
    with contextlib.redirect_stdout(out):ns['deco_bufr']()
    msgs=ns.get('datas_messages',[])
    if not msgs:raise ValueError('no decoded messages')
    m=msgs[0]
    def f(k):return float(m[k][0])
    rows,cols=int(f('Number of pixels per column')),int(f('Number of pixels per row'))
    pixel_keys=[k for k in m if 'pixel value' in k.lower()]
    if 'Pixel value (4 bits)' not in pixel_keys:raise ValueError('unexpected reflectivity data key '+str(pixel_keys))
    raw=np.asarray(m['Pixel value (4 bits)'],dtype=float)
    metadata={k:str(v[:4]) for k,v in m.items() if isinstance(v,list) and 'pixel value' not in k.lower()}
    rec['metadata']=metadata
    rec['dimensions']=[rows,cols]
    if rows!=720 or cols not in (256,1066,1067):raise ValueError(f'unexpected polar geometry {rows}x{cols}')
    if raw.size==rows*cols+80:rec['lookup_prefix']=raw[:80].tolist();raw=raw[80:]
    if raw.size!=rows*cols or np.any(~np.isfinite(raw)) or np.any(raw!=np.floor(raw)):raise ValueError('unexpected reflectivity size/codes')
    gate=f('Longueur de la porte distance apres integration')
    az=f("Increment de l'azimut entre chaque tir de l'image polaire")
    if gate not in (240,1000) or abs(az-.5)>1e-6 or f('Co-ordinate grid type')!=1:raise ValueError('invalid polar geometry')
    lat,lon=f('Latitude (high accuracy)'),f('Longitude (high accuracy)')
    elev=f('Antenna elevation')
    t=datetime(*(int(f(k)) for k in ('Year','Month','Day','Hour','Minute','Second')),tzinfo=timezone.utc)
    if not (-6<=lon<=4 and 47<=lat<=51) or not 0<=elev<=1.5 or abs((stamp(rec['catalog_time'])-t).total_seconds())>360:raise ValueError('invalid site, angle or scan timestamp')
    # Preserve the validated 80-code PAG reflectivity mapping and reject unsupported
    # PAM coding unless the first message metadata and lookup agree with that format.
    rec.update(gate_m=gate,azimuth_step_deg=az,lat=lat,lon=lon,elevation_deg=elev,scan_time=t.isoformat(),raw_code_counts={str(int(k)):int(v) for k,v in Counter(raw).most_common()})
    if np.any(~((raw>=0)&(raw<=79)|(raw==255))):raise ValueError('unexpected raw reflectivity code')
    z=np.where((raw>=2)&(raw<=79),raw-11,np.nan).reshape(rows,cols)
    rec['valid_echo_fraction']=float(np.isfinite(z).mean())
    return z,rec
def grid():
    # 500 m Lambert-93 independent comparison grid, no claim of 500m true resolution.
    to_geo=Transformer.from_crs(2154,4326,always_xy=True)
    to_map=Transformer.from_crs(4326,2154,always_xy=True)
    xs,ys=to_map.transform([-2.2,2.1,-2.2,2.1],[48.1,48.1,50.1,50.1])
    xx,yy=np.meshgrid(np.arange(min(xs),max(xs)+500,500),np.arange(max(ys),min(ys)-500,-500))
    return to_geo.transform(xx,yy),xx.shape
def project(z,rec,lon,lat,sense=1,offset=0):
    g=Geod(ellps='WGS84');az,_,dist=g.inv(np.full(lon.shape,rec['lon']),np.full(lat.shape,rec['lat']),lon,lat)
    # Index nearest native sample without interpolating. Unknown/undetected remains NaN.
    slant=dist/np.cos(np.deg2rad(rec['elevation_deg']))
    gate=np.floor(slant/rec['gate_m']).astype(int)
    ray=np.rint((sense*az+offset)%360/rec['azimuth_step_deg']).astype(int)%z.shape[0]
    mask=(gate>=0)&(gate<z.shape[1])&(dist<=180000)&(dist>=3000)
    result=np.full(lon.shape,np.nan);result[mask]=z[ray[mask],gate[mask]]
    return result,dist
def image(z,mm,t,reference_time):
    def color(rate):
        palette=np.array([(62,70,80),(61,56,145),(30,115,213),(20,192,218),(18,173,55),(255,220,0),(255,130,0),(195,0,0)],np.uint8)
        return palette[np.searchsorted([.1,.3,1,3,8,15,30],np.nan_to_num(rate,nan=0))]
    rate=np.where(np.isfinite(z),((10**(z/10))/200)**(1/1.6),np.nan)
    a=color(rate);a[~np.isfinite(rate)]=(100,100,100)
    b=color(mm*12);b[~np.isfinite(mm)]=(100,100,100)
    left,right=Image.fromarray(a),Image.fromarray(b);w,h=left.size
    out=Image.new('RGB',(2*w+12,h+50),'#17232d');out.paste(left,(0,40));out.paste(right,(w+12,40))
    d=ImageDraw.Draw(out);d.text((5,5),'PILOTE REFLECTIVITE - Z/R indicatif\n'+t,fill='white');d.text((w+17,5),'MOSAÏQUE LAME D EAU - MF\n'+reference_time,fill='white')
    out.save(ROOT/'comparison.png')
def main():
    report={'source':'Météo-France Open Data','stage':'research only; no live publication','stations':STATIONS,'measurements':[],'errors':[]}
    target=utc().replace(second=0,microsecond=0);target-=timedelta(minutes=target.minute%5)
    wrote={};received={};reference_first=None
    for attempt in range(7):
        def read(st):
            try:return st,catalog(st,'PAM')
            except Exception as e:return st,str(type(e).__name__)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            result=dict(pool.map(read,STATIONS))
        try:nat=national_catalog()
        except Exception:nat=None
        now=utc()
        for st,rows in result.items():
            if isinstance(rows,list) and rows:
                t=rows[0][0]
                if t>=target and st not in received:received[st]=now.isoformat()
                if st not in wrote or rows[0]>wrote[st]:wrote[st]=rows[0]
        if nat and nat>=target and reference_first is None:reference_first=now.isoformat()
        report['measurements'].append({'checked':now.isoformat(),'target':target.isoformat(),'national':nat.isoformat() if nat else None,'PAM':{st:r[0][0].isoformat() if isinstance(r,list) and r else str(r)[:80] for st,r in result.items()}})
        print('PILOT TIMING',json.dumps(report['measurements'][-1]),flush=True)
        if len(received)>=3 and reference_first:break
        if attempt<6:time.sleep(15)
    report.update(target=target.isoformat(),first_pam=received,first_national=reference_first)
    recs=[]
    for st,row in wrote.items():
        try:recs.append(raw_get(row,st,'PAM'))
        except Exception as e:report['errors'].append({'station':st,'stage':'download','error':type(e).__name__})
    tables,notebook=decoder_setup();decoded=[]
    for r in recs:
        try:
            z,r=decode(r,tables,notebook);decoded.append((z,r));print('DECODED',r['station'],r['kind'],r['dimensions'],r['gate_m'],r['scan_time'],flush=True)
        except Exception as e:
            report['errors'].append({'station':r['station'],'stage':'PAM decode','error':str(e)[:200],'metadata':r.get('metadata')})
            # Fallback to corrected PAG for a provisional 1-km radar, not a 240m claim.
            try:
                rows=catalog(r['station'],'PAG')
                if not rows:raise ValueError('no PAG')
                p=raw_get(rows[0],r['station'],'PAG');z,p=decode(p,tables,notebook);decoded.append((z,p));print('DECODED FALLBACK',p['station'],p['dimensions'],p['gate_m'])
            except Exception as e2:report['errors'].append({'station':r['station'],'stage':'PAG decode','error':str(e2)[:200]})
    report['decoded']=[r for z,r in decoded]
    if not decoded:
        (ROOT/'report.json').write_text(json.dumps(report,indent=2));raise ValueError('no independently decoded station')
    lon,lat=grid()[0];best=np.full(lon.shape,np.nan);distance=np.full(lon.shape,np.inf)
    # Restrict contributors to modal exact catalog time, so moving cells are not
    # combined across different five-minute reference times.
    cycle=Counter(r['catalog_time'] for z,r in decoded).most_common(1)[0][0]
    for z,r in decoded:
        if r['catalog_time']!=cycle:continue
        zz,dd=project(z,r,lon,lat)
        select=np.isfinite(zz)&(dd<distance);best[select]=zz[select];distance[select]=dd[select]
    try:
        raw,dt=mosaic_get();ref=mosaic_parse(raw,dt);mm,q=mosaic_sample(ref,lon,lat)
        report['reference_time']=dt.isoformat();report['mosaic_cycle']=cycle;report['same_cycle']=dt==stamp(cycle)
        if report['same_cycle']:
            good=np.isfinite(best)&np.isfinite(mm)&(q>=60)&(q<=100)
            report['matched_echo_gate_count']=int(good.sum())
            if good.any():
                rate=(10**(best[good]/10)/200)**(1/1.6);report['conditional_echo_rate_mae_mmh']=float(np.mean(np.abs(rate-mm[good]*12)))
                report['comparison_caveat']='Valid reflectivity echoes only, no dry/undetect interpretation; Z-R not quantitative QPE.'
        image(best,mm,cycle,dt.isoformat())
    except Exception as e:report['errors'].append({'stage':'reference comparison','error':type(e).__name__})
    report['publication_allowed']=False
    (ROOT/'report.json').write_text(json.dumps(report,indent=2))
    print('PILOT REPORT',json.dumps({k:v for k,v in report.items() if k not in ('decoded','measurements','errors')}),flush=True)
if __name__=='__main__':main()
