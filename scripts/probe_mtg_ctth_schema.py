#!/usr/bin/env python3
"""One-shot official CTTH schema probe; no secrets, no raw data published."""
import datetime as dt, json, os, re, tempfile, zipfile
from pathlib import Path
from netCDF4 import Dataset
from collect_mtg_cloud_mask import product_end, iso, UTC
COLLECTION="EO:EUM:DAT:0681"
LIMIT=800_000_000

def plain(v):
    if hasattr(v,"tolist"): v=v.tolist()
    if isinstance(v,bytes): return v.decode("utf-8","replace")
    if isinstance(v,list): return [plain(x) for x in v[:100]]
    return v if isinstance(v,(str,int,float,bool,type(None))) else str(v)[:500]

def inventory(group,path="/"):
    rows=[]
    for name,v in group.variables.items():
        attrs={k:plain(v.getncattr(k)) for k in ("standard_name","long_name","units","flag_values","flag_masks","flag_meanings","ancillary_variables","valid_range","scale_factor","add_offset","_FillValue","grid_mapping") if k in v.ncattrs()}
        rows.append({"path":path+name,"shape":list(v.shape),"dtype":str(v.dtype),"attrs":attrs})
    for name,g in group.groups.items():
        rows.extend(inventory(g,path+name+"/"))
    return rows

def probe():
    import eumdac
    now=dt.datetime.now(UTC)
    key,secret=(os.environ.get(k,"").strip() for k in ("EUMETSAT_CONSUMER_KEY","EUMETSAT_CONSUMER_SECRET"))
    if not key or not secret: raise RuntimeError("credentials unavailable")
    store=eumdac.DataStore(eumdac.AccessToken((key,secret)))
    candidates=[]
    for p in store.get_collection(COLLECTION).search(dtstart=(now-dt.timedelta(minutes=90)).replace(tzinfo=None),dtend=now.replace(tzinfo=None)):
        try:
            end=product_end(p)
            if dt.timedelta(0)<=now-end<=dt.timedelta(minutes=60): candidates.append((end,str(p),p))
        except ValueError: pass
    if not candidates: raise RuntimeError("no recent CTTH product")
    end,_,p=max(candidates,key=lambda x:(x[0],x[1]))
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp); archive=root/"ctth.zip"
        with p.open() as src,archive.open("wb") as dst:
            n=0
            while chunk:=src.read(1024*1024):
                n+=len(chunk)
                if n>LIMIT: raise ValueError("download exceeds bound")
                dst.write(chunk)
        with zipfile.ZipFile(archive) as z:
            members=[m for m in z.infolist() if m.filename.lower().endswith(".nc")]
            if not members or len(members)>8 or sum(m.file_size for m in members)>LIMIT: raise ValueError("unexpected archive")
            docs=[]
            for idx,m in enumerate(members):
                local=root/("sample-"+str(idx)+".nc")
                with z.open(m) as src,local.open("wb") as dst:
                    n=0
                    while chunk:=src.read(1024*1024):
                        n+=len(chunk)
                        if n>m.file_size or n>LIMIT: raise ValueError("expanded size exceeds bound")
                        dst.write(chunk)
                with Dataset(local) as ds: docs.append({"index":idx,"bytes":m.file_size,"variables":inventory(ds)})
    result={"collection":COLLECTION,"observation_utc":iso(end),"files":docs}
    print(json.dumps(result,indent=2,allow_nan=True)[:100000])
if __name__=="__main__":
    try: probe()
    except Exception as e:
        print("CTTH probe failed:",type(e).__name__)
        raise SystemExit(1)
