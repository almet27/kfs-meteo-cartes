import datetime as dt, json, os, re, statistics, gzip, csv, io, urllib.request, concurrent.futures, time
from pathlib import Path
import argparse
parser=argparse.ArgumentParser();parser.add_argument('--output',default='/tmp/kfs-itn/itn-current.json');parser.add_argument('--days-output',default=None);parser.add_argument('--normals',default=None);args=parser.parse_args(); D=Path(args.output).parent;D.mkdir(parents=True,exist_ok=True)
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
NORMS_URL='https://raw.githubusercontent.com/almet27/kfs-meteo-cartes/main/climato/france/itn-normals-1991-2020.json'
norms=json.loads(Path(args.normals).read_text() if args.normals else get(NORMS_URL))
assert norms['schema']==1 and norms['period']=='1991–2020' and set(norms['stations'])==set(STATIONS)
tstations=[s for s in STATIONS if norms['stations'][s]['temperature']]
rstations=[s for s in STATIONS if norms['stations'][s]['rain']]
assert len(tstations)>=25 and len(rstations)>=25
def normal(s,key,day):
 v=norms['stations'][s][key]
 if day=='0229':return (v['0228']+v['0301'])/2
 return v[day]
meta=json.loads(get(DS));urls={}
for r in meta['resources']:
 m=re.fullmatch(r'QUOT_departement_(\d{2})_periode_(\d{4})-(\d{4})_RR-T-Vent',r.get('title',''))
 if m and int(m[2])<=YEAR<=int(m[3]):urls[m[1]]=r['url']
assert len(STATIONS)==30 and len(set(STATIONS))==30
assert all(s[:2] in urls for s in STATIONS), (set(s[:2] for s in STATIONS)-urls.keys())
def station(code):
 b=get(urls[code[:2]]); csvtext=gzip.decompress(b).decode('utf-8-sig',errors='replace'); reader=csv.DictReader(io.StringIO(csvtext),delimiter=';'); fields=reader.fieldnames
 if not all(x in fields for x in ('NUM_POSTE','AAAAMMJJ','TN','TX','QTN','QTX','RR','QRR')):raise RuntimeError(f'{code}: invalid columns {fields}')
 result={}
 for r in reader:
  if r['NUM_POSTE']!=code:continue
  date=r['AAAAMMJJ'];
  if not date.startswith(str(YEAR)):continue
  date=dt.datetime.strptime(date,'%Y%m%d').date()
  if not START<=date<=END:continue
  def val(k,q):
   if r[q] not in ('0','1','9'):return None
   try:return float(r[k])
   except (TypeError,ValueError):return None
  tn, tx, rr = val('TN','QTN'),val('TX','QTX'),val('RR','QRR')
  temp=(tn+tx)/2 if tn is not None and tx is not None and -45<tn<=tx<55 else None
  rain=rr if rr is not None and 0<=rr<=600 else None
  result[date]={'t':temp,'tn':tn if temp is not None else None,'tx':tx if temp is not None else None,'r':rain}
 print(code,len(result),max(result) if result else None,flush=True)
 return code,result
with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool: data=dict(pool.map(station,STATIONS))
days=[];missing=[]
for j in range((END-START).days+1):
 d=START+dt.timedelta(days=j);md=d.strftime('%m%d')
 valid={s:data[s][d] for s in STATIONS if d in data[s]}
 tv=[(s,x) for s,x in valid.items() if x['t'] is not None]
 tp=[(s,x) for s,x in tv if s in tstations]
 rp=[(s,x) for s,x in valid.items() if s in rstations and x['r'] is not None]
 if len(tv)>=29 and len(tp)>=len(tstations)-1 and len(rp)>=len(rstations)-1:
  days.append({'date':d.isoformat(),'itn':round(statistics.mean(x['t'] for _,x in tv),4),'stations':len(tv),
   't_anomaly':statistics.mean(x['t']-normal(s,'temperature',md) for s,x in tp),
   'rain':statistics.mean(x['r'] for _,x in rp),'rain_normal':statistics.mean(normal(s,'rain',md) for s,x in rp),
   't_coverage':len(tp),'r_coverage':len(rp),'frost':statistics.mean(x['tn']<0 for _,x in tv),
   'hot':statistics.mean(x['tx']>=30 for _,x in tv),'min':min(x['tn'] for _,x in tv),'max':max(x['tx'] for _,x in tv)})
 else:missing.append((d.isoformat(),len(tv),len(tp),len(rp)))
valid={x['date']:x for x in days};prefix=[]
for i in range((END-START).days+1):
 day=(START+dt.timedelta(days=i)).isoformat()
 if day not in valid:break
 prefix.append(valid[day])
if len(prefix)!=len(days): raise RuntimeError(f'Gap in available daily series: {missing[:20]}')
def measures(p):
 if not p:return {}
 rr=sum(x['rain'] for x in p);nr=sum(x['rain_normal'] for x in p)
 return {'mean_c':round(statistics.mean(x['itn'] for x in p),3),
  'temperature_anomaly_c':round(statistics.mean(x['t_anomaly'] for x in p),3),
  'rain_mm':round(rr,2),'rain_normal_mm':round(nr,2),
  'rain_anomaly_pct': round(100*(rr/nr-1),2) if nr>0 else None,
  'frost_days_mean':round(sum(x['frost'] for x in p),2),'hot_days_mean':round(sum(x['hot'] for x in p),2),
  'lowest_c':round(min(x['min'] for x in p),1),'highest_c':round(max(x['max'] for x in p),1)}
summary={'schema':1,'year':YEAR,'from':START.isoformat(),'to':prefix[-1]['date'] if prefix else None,'days':len(prefix),'days30':sum(x['stations']==30 for x in prefix),'days29':sum(x['stations']==29 for x in prefix),'mean_c':None,'station_count':30,'station_ids':STATIONS,'source':'Météo-France – données climatologiques de base quotidiennes (Licence Ouverte 2.0)','source_url':'https://www.data.gouv.fr/datasets/donnees-climatologiques-de-base-quotidiennes','generated_utc':dt.datetime.now(dt.timezone.utc).isoformat(),'method':'Calcul KFS provisoire. Température : moyenne journalière des TN/TX des 30 stations de référence. Anomalies : comparaison à la même date et aux mêmes stations disponibles, normales quotidiennes 1991–2020 (au moins 20 observations historiques valides par date et station). Précipitations : cumul des moyennes journalières des stations du panel disposant de normales ; non une moyenne surfacique SAFRAN. 29 février : moyenne du 28 février et 1er mars. Codes qualité 0/1/9 pour observations courantes, 0/1 pour normales. Jours de gel et de chaleur : moyenne des stations.'}
summary.update(measures(prefix));summary['normal_period']='1991–2020';summary['temperature_normal_stations']=len(tstations);summary['rain_normal_stations']=len(rstations)
if prefix:
 summary['temperature_min_daily_stations']=min(x['t_coverage'] for x in prefix);summary['rain_min_daily_stations']=min(x['r_coverage'] for x in prefix)
 summary['months']=[dict(month=m,days=len(p),**measures(p)) for m in range(1,13) if (p:=[x for x in prefix if int(x['date'][5:7])==m])]
Path(args.output).write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
if args.days_output:Path(args.days_output).write_text(json.dumps(prefix,ensure_ascii=False))
print(json.dumps(summary,ensure_ascii=False),flush=True)
