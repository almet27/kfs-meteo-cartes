#!/usr/bin/env python3
"""KFS atlas Z500 v7 — same scientific scale, geographic domain and labels for all models."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import numpy as np
import matplotlib.pyplot as plt
import matplotlib.patheffects as pe
from matplotlib.colors import LinearSegmentedColormap, BoundaryNorm
import cartopy.crs as ccrs
import cartopy.feature as cf

STYLE_VERSION="kfs-z500-v7"
EXTENT=(-65,40,30,85)
NAVY="#0b2444"
WHITE="#f4f8ff"
LEVELS=np.arange(452,617,2)
# Fixed levels in dam; never autoscale by run, model or lead.
ANCHORS=[(452,"#290039"),(480,"#79009f"),(496,"#bd20ff"),(508,"#4b08e2"),
         (520,"#0526e4"),(532,"#0066ff"),(540,"#00c6ff"),(548,"#00efd4"),
         (556,"#08d263"),(564,"#8af522"),(572,"#fff000"),(580,"#ffb000"),
         (588,"#ff6600"),(596,"#ee271b"),(604,"#b90021"),(616,"#590019")]
CMAP=LinearSegmentedColormap.from_list("kfs_atlas_z500_v7",[(float(v-452)/164,c) for v,c in ANCHORS],N=256)
CMAP.set_under("#260032")
CMAP.set_over("#3b0711")
NORM=BoundaryNorm(LEVELS,CMAP.N)

def pressure_centres(lon,lat,p):
    """Native-grid local extrema, with prominence and spacing filters; no inferred cyclone positions."""
    lon=np.asarray(lon);lat=np.asarray(lat);p=np.asarray(p)
    dx=float(np.median(np.abs(np.diff(lon))));dy=float(np.median(np.abs(np.diff(lat))))
    if not (dx>0 and dy>0): return []
    # Separable rolling extrema (about 4° diameter); skip edges and missing data.
    rx=max(1,int(round(2/dx)));ry=max(1,int(round(2/dy)))
    valid=np.isfinite(p)
    found=[]
    for symbol,sign in (("D",1),("A",-1)):
        a=np.where(valid,sign*p,np.inf)
        if a.shape[0]<=2*ry or a.shape[1]<=2*rx:continue
        row=np.lib.stride_tricks.sliding_window_view(a,2*rx+1,axis=1).min(axis=-1)
        low=np.lib.stride_tricks.sliding_window_view(row,2*ry+1,axis=0).min(axis=-1)
        inside=a[ry:a.shape[0]-ry,rx:a.shape[1]-rx]
        ys,xs=np.where(np.isfinite(inside)&(inside==low))
        candidates=[]
        for i,j in zip(ys+ry,xs+rx):
            x,y=float(lon[j]),float(lat[i]);v=float(p[i,j])
            if not (-61<x<36 and 34<y<81):continue
            if (symbol=="D" and v>1010) or (symbol=="A" and v<1018):continue
            patch=a[i-ry:i+ry+1,j-rx:j+rx+1]
            rim=np.concatenate((patch[0],patch[-1],patch[1:-1,0],patch[1:-1,-1]))
            if not np.isfinite(rim).all() or np.median(rim)-a[i,j]<1.0:continue
            candidates.append((a[i,j],x,y,v,symbol))
        candidates.sort()
        for _,x,y,v,symbol in candidates:
            if all(np.hypot((x-u)*max(.3,np.cos(np.radians((y+w)/2))),y-w)>=6 for u,w,_,_ in found):
                found.append((x,y,v,symbol))
                if sum(t[3]==symbol for t in found)>=5:break
    return found

def render_z500(lon,lat,z,p,model,run,step,source):
    """z: decametres; p: hPa. All contours and centres come from the supplied model grids."""
    lon=np.asarray(lon);lat=np.asarray(lat);z=np.asarray(z);p=np.asarray(p)
    if z.shape!=p.shape or z.shape!=(len(lat),len(lon)) or not np.isfinite(z).all() or not np.isfinite(p).all():
        raise ValueError("Invalid Z500/MSLP grid")
    if not 4000<np.median(z)*10<6500 or not 900<np.median(p)<1100:
        raise ValueError("Invalid Z500/MSLP units")
    if isinstance(run,str):run=datetime.fromisoformat(run.replace("Z","+00:00"))
    if run.tzinfo is None:run=run.replace(tzinfo=timezone.utc)
    run=run.astimezone(timezone.utc);valid=run+timedelta(hours=step)
    fig=plt.figure(figsize=(14,8.15),dpi=155,facecolor=NAVY)
    fig._kfs_full_bleed=True
    try:
        # Keep the existing Europe/Atlantic geographic domain and projection.
        ax=fig.add_axes([0,.10,1,.90],projection=ccrs.PlateCarree())
        ax.set_extent(EXTENT,crs=ccrs.PlateCarree())
        ax.set_facecolor("#dceaf3")
        tr=ccrs.PlateCarree()
        shade=ax.contourf(lon,lat,z,levels=LEVELS,cmap=CMAP,norm=NORM,extend="both",transform=tr,zorder=1)
        ax.coastlines("50m",linewidth=.95,color="#090909",zorder=3)
        ax.add_feature(cf.BORDERS.with_scale("50m"),linewidth=.82,edgecolor="#090909",zorder=3)
        lines=ax.contour(lon,lat,p,levels=np.arange(916,1085,4),colors="#FFFFFF",linewidths=1.55,
                         linestyles="solid",transform=tr,zorder=4)
        labels=ax.clabel(lines,inline=True,inline_spacing=5,fmt="%d",fontsize=7.8,colors=NAVY)
        for t in labels:
            t.set_fontweight("bold")
            t.set_bbox(dict(boxstyle="round,pad=.14",facecolor=WHITE,edgecolor="none",alpha=.97))
            t.set_zorder(5)
        for x,y,v,symbol in pressure_centres(lon,lat,p):
            ax.text(x,y,f"{symbol}\n{v:.0f}",transform=tr,ha="center",va="center",color="white",fontsize=13,
                    fontweight="bold",linespacing=.9,zorder=6,
                    path_effects=[pe.Stroke(linewidth=3,foreground=NAVY),pe.Normal()])
        ax.spines["geo"].set_visible(False)
        # Direct-on-map editorial overlays; UTC run and French local validity.
        local=valid.astimezone(ZoneInfo("Europe/Paris"))
        days=("Lundi","Mardi","Mercredi","Jeudi","Vendredi","Samedi","Dimanche")
        months=("janvier","février","mars","avril","mai","juin","juillet","août","septembre","octobre","novembre","décembre")
        date_label=f"{days[local.weekday()]} {local.day} {months[local.month-1]} {local.year}"
        text_outline=[pe.Stroke(linewidth=2.5,foreground="#10233b"),pe.Normal()]
        ax.text(.014,.979,date_label,transform=ax.transAxes,ha="left",va="top",
                color="#FFFFFF",fontsize=14,fontfamily="DejaVu Sans Mono",fontweight="bold",zorder=10,path_effects=text_outline)
        ax.text(.014,.937,f"{local:%H:%M} locale",transform=ax.transAxes,ha="left",va="top",
                color="#FFFFFF",fontsize=21,fontfamily="DejaVu Sans Mono",fontweight="bold",zorder=10,path_effects=text_outline)
        ax.text(.986,.979,f"{model}  ·  Run {run:%d/%m/%Y} à {run:%HZ}  ·  +{step} h",
                transform=ax.transAxes,ha="right",va="top",color="white",fontsize=12,
                fontfamily="DejaVu Sans Mono",fontweight="bold",zorder=10,bbox=dict(facecolor="#080f18",edgecolor="none",pad=6,alpha=.92))
        ax.text(.014,.018,"Z500 & pression au sol",transform=ax.transAxes,ha="left",va="bottom",
                color="white",fontsize=15,fontweight="bold",zorder=10,path_effects=text_outline)
        ax.text(.986,.018,f"KFS MÉTÉO  ·  {source}",transform=ax.transAxes,ha="right",va="bottom",
                color="white",fontsize=10,fontweight="bold",zorder=10,path_effects=text_outline)
        # Compact horizontal legend below the map, preserving fixed levels and extremes.
        cax=fig.add_axes([.195,.044,.78,.027])
        cb=fig.colorbar(shade,cax=cax,orientation="horizontal",
                        ticks=np.arange(452,617,8),extend="both")
        cb.ax.tick_params(colors=WHITE,labelsize=9,length=3,width=.7,pad=2)
        cb.outline.set_edgecolor("#c8dcec");cb.outline.set_linewidth(.7)
        fig.text(.014,.060,"Z500 (dam)",color=WHITE,fontsize=12,fontweight="bold")
        fig.text(.014,.029,"Isobares : 4 hPa",color=WHITE,fontsize=10)
        return fig
    except Exception:
        plt.close(fig)
        raise


def style_atlas_frame(fig):
    """Unify the non-data frame and legends, never the meteorological palette."""
    fig.set_facecolor(NAVY)
    for ax in fig.axes:
        ax.title.set_color(WHITE)
        # Keep map fills, isolines and labels exactly as drawn by each renderer.
        if hasattr(ax, "projection"):
            continue
        ax.set_facecolor(NAVY)
        ax.tick_params(axis="both", colors=WHITE)
        ax.xaxis.label.set_color(WHITE)
        ax.yaxis.label.set_color(WHITE)
        ax.xaxis.get_offset_text().set_color(WHITE)
        ax.yaxis.get_offset_text().set_color(WHITE)
        for spine in ax.spines.values():
            spine.set_color("#c8dcec")
    return fig
