import datetime as dt, json, os, re, statistics, gzip, csv, io, urllib.request, concurrent.futures, time
from pathlib import Path
import argparse
parser=argparse.ArgumentParser();parser.add_argument('--output',default='/tmp/kfs-itn/itn-current.json');parser.add_argument('--days-output',default=None);args=parser.parse_args(); D=Path(args.output).parent;D.mkdir(parents=True,exist_ok=True)
STATIONS='06088001 13054001 14137001 16089001 20148001 21473001 25056001 26198001 29075001 30189001 31069001 33281001 35281001 36063001 44020001 45055001 47091001 51449002 54526001 58160001 59343001 63113001 64549001 66136001 67124001 69029001 72181001 73054001 75114001 86027001'.split()
YEAR=dt.datetime.now(dt.timezone.utc).year
END=dt.datetime.now(dt.timezone.utc).date()-dt.timedelta(days=1)
START=dt.date(YEAR,1,1)
DS='https://www.data.gouv.fr/api/1/datasets/6569b51ae64326786e4e8e1a/'
def get(url,tries=3):
 for i in range(tries):
  try:
   with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'KFS-Meteo-ITN/1.0; climatology public data'}),timeout=30) as r: return r.read()
  except Exception:
   if i==tries-1:raise
   time.sleep(2**i)
meta=json.loads(get(DS));urls={}
for r in meta['resources']:
 m=re.fullmatch(r'QUOT_departement_(\d{2})_periode_(\d{4})-(\d{4})_RR-T-Vent',r.get('title',''))
 if m and int(m[2])<=YEAR<=int(m[3]):urls[m[1]]=r['url']
assert len(STATIONS)==30 and len(set(STATIONS))==30
assert all(s[:2] in urls for s in STATIONS), (set(s[:2] for s in STATIONS)-urls.keys())
def station(code):
 b=get(urls[code[:2]]); csvtext=gzip.decompress(b).decode('utf-8-sig',errors='replace'); reader=csv.DictReader(io.StringIO(csvtext),delimiter=';'); fields=reader.fieldnames
 if not all(x in fields for x in ('NUM_POSTE','AAAAMMJJ','TN','TX','QTN','QTX')):raise RuntimeError(f'{code}: invalid columns {fields}')
 result={}
 for r in reader:
  if r['NUM_POSTE']!=code:continue
  date=r['AAAAMMJJ'];
  if not date.startswith(str(YEAR)):continue
  date=dt.datetime.strptime(date,'%Y%m%d').date()
  if not START<=date<=END:continue
  # Standard climatological Tn and Tx; quality codes 0/1 validated or 9 passed first-level filters (provisional). Reject suspect quality code 2.
  if r['QTN'] not in ('0','1','9') or r['QTX'] not in ('0','1','9'):continue
  try:tn,tx=float(r['TN']),float(r['TX'])
  except (TypeError,ValueError):continue
  if not (-45<tn<=tx<55):continue
  result[date]=(tn+tx)/2
 print(code,len(result),max(result) if result else None,flush=True)
 return code,result
with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool: data=dict(pool.map(station,STATIONS))
days=[];missing=[]
for j in range((END-START).days+1):
 d=START+dt.timedelta(days=j)
 vals=[data[s][d] for s in STATIONS if d in data[s]]
 if len(vals)>=29:days.append({'date':d.isoformat(),'itn':round(statistics.mean(vals),4),'stations':len(vals)})
 else:missing.append((d.isoformat(),len(vals)))
# Require contiguous coverage from January 1; skip trailing dates not yet published.
valid={x['date']:x for x in days};prefix=[]
for i in range((END-START).days+1):
 day=(START+dt.timedelta(days=i)).isoformat()
 if day not in valid:break
 prefix.append(valid[day])
if len(prefix)!=len(days): raise RuntimeError(f'Gap in available daily series: {missing[:20]}')
summary={'schema':1,'year':YEAR,'from':START.isoformat(),'to':prefix[-1]['date'] if prefix else None,'days':len(prefix),'days30':sum(x['stations']==30 for x in prefix),'days29':sum(x['stations']==29 for x in prefix),'mean_c':round(statistics.mean(x['itn'] for x in prefix),3) if prefix else None,'station_count':30,'station_ids':STATIONS,'source':'Météo-France – données climatologiques de base quotidiennes (Licence Ouverte 2.0)','source_url':'https://www.data.gouv.fr/datasets/donnees-climatologiques-de-base-quotidiennes','generated_utc':dt.datetime.now(dt.timezone.utc).isoformat(),'method':'Moyenne arithmétique des valeurs journalières (TN+TX)/2 des 30 stations de référence ; journées à 29 stations signalées ; codes qualité 0, 1, 9. Calcul KFS provisoire, distinct de la publication officielle.'}
Path(args.output).write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
if args.days_output:Path(args.days_output).write_text(json.dumps(prefix,ensure_ascii=False))
print(json.dumps(summary,ensure_ascii=False),flush=True)
