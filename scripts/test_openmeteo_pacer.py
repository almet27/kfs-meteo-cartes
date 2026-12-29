#!/usr/bin/env python3
"""Unit tests for budget pacing and reuse; no external API calls."""
import math, tempfile, unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs,urlsplit
import kfs_openmeteo_pacer as pace
import kfs_weather_cache as cache
import build_hourly_web as hourly

class OpenMeteoBudgetTests(unittest.TestCase):
    def test_batch_cost_and_spacing(self):
        clock=[0.0]
        u="https://api.open-meteo.com/v1/forecast?latitude="+",".join(["1"]*25)+"&hourly="+",".join(["a"]*19)
        with patch.object(pace.time,"monotonic",side_effect=lambda:clock[0]),patch.object(pace.time,"sleep",side_effect=lambda n:clock.__setitem__(0,clock[0]+n)),patch.object(pace,"_next",0.0):
            ticks=[]
            for _ in range(10):
                self.assertTrue(math.isclose(pace.pace_openmeteo(u),47.5));ticks.append(clock[0])
            self.assertGreaterEqual(ticks[1],9.5)
            self.assertGreaterEqual(ticks[-1],85)
    def test_cached_batch_resume_same_run(self):
        with tempfile.TemporaryDirectory() as td:
            out=Path(td)/"out";out.mkdir()
            t=datetime(2026,12,29,12,15,tzinfo=timezone.utc)
            class FakeDatetime(datetime):
                now_value=t
                @classmethod
                def now(cls,tz=None):return cls.now_value
            source={"ecmwf_ifs025":{"initialisation_time":100,"availability_time":200}}
            calls=[]
            def forecast(url):
                q=parse_qs(urlsplit(url).query)
                calls.append(q)
                a=datetime.fromisoformat(q["start_hour"][0]);z=datetime.fromisoformat(q["end_hour"][0])
                stamps=[(a+timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(int((z-a).total_seconds()/3600)+1)]
                return [{"hourly":{"time":stamps,"temperature_2m":[5]*len(stamps)},"elevation":100} for _ in q["latitude"][0].split(",")]
            pts=[[.1+i*.01,48] for i in range(30)]
            with patch.object(hourly,"WEATHER_CACHE_ROOT",Path(td)),patch.object(cache,"ROOT",Path(td)),patch.object(cache,"BLOCK",Path(td)/"cooldown.json"),patch.object(hourly,"OUT",out),patch.object(hourly,"datetime",FakeDatetime),patch.object(hourly,"charge_forecast",side_effect=forecast),patch.object(hourly.time,"sleep",lambda n:None):
                with patch.object(hourly,"verify_same_cycle",side_effect=TimeoutError("metadata failed")):
                    with self.assertRaises(TimeoutError):hourly.build("ifs","ecmwf_ifs025",pts,source)
                self.assertEqual(len(calls),2);self.assertFalse((out/"ifs.json").exists())
                FakeDatetime.now_value=t+timedelta(hours=3)
                with patch.object(hourly,"verify_same_cycle",return_value=None):hourly.build("ifs","ecmwf_ifs025",pts,source)
                self.assertEqual(len(calls),2,"same-cycle retry must use both cached lots")
                import json
                d=json.loads((out/"ifs.json").read_text())
                self.assertEqual(d["fetched_utc"],t.isoformat())
                self.assertEqual(len(d["times"]),168)
                self.assertEqual(d["source_runs"],source)
if __name__=="__main__":unittest.main()
