#!/usr/bin/env python3
"""KFS atlas Z500 v2 — same scientific scale, geographic domain and labels for all models."""
from datetime import datetime, timedelta, timezone
import numpy as np
import matplotlib.pyplot as plt
import matplotlib.patheffects as pe
from matplotlib.colors import LinearSegmentedColormap, BoundaryNorm
from matplotlib.patches import Rectangle, FancyBboxPatch
import cartopy.crs as ccrs
import cartopy.feature as cf

STYLE_VERSION="kfs-z500-v3"
EXTENT=(-65,40,30,85)
NAVY="#0b2444"
WHITE="#f4f8ff"
LEVELS=np.arange(452,617,4)
# Fixed levels in dam; never autoscale by run, model or lead.
ANCHORS=[(452,"#350047"),(480,"#7805a8"),(496,"#a519ed"),(508,"#4821d3"),
         (520,"#0833d6"),(532,"#006af4"),(540,"#00b9ef"),(548,"#18dfcd"),
         (556,"#12c776"),(564,"#74e629"),(572,"#f7ef10"),(580,"#ffbe0b"),
         (588,"#f56c12"),(596,"#d92921"),(604,"#a10e18"),(616,"#530a18")]
CMAP=LinearSegmentedColormap.from_list("kfs_atlas_z500_v2",[(float(v-452)/164,c) for v,c in ANCHORS],N=256)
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
    fig=plt.figure(figsize=(14,9),dpi=155,facecolor=NAVY)
    fig._kfs_full_bleed=True
    try:
        # Keep the existing Europe/Atlantic geographic domain and projection.
        ax=fig.add_axes([.012,.075,.858,.81],projection=ccrs.PlateCarree())
        ax.set_extent(EXTENT,crs=ccrs.PlateCarree())
        ax.set_facecolor("#dceaf3")
        tr=ccrs.PlateCarree()
        shade=ax.contourf(lon,lat,z,levels=LEVELS,cmap=CMAP,norm=NORM,extend="both",transform=tr,zorder=1)
        ax.coastlines("110m",linewidth=.65,color="#14242c",zorder=3)
        ax.add_feature(cf.BORDERS,linewidth=.43,edgecolor="#14242c",zorder=3)
        lines=ax.contour(lon,lat,p,levels=np.arange(916,1085,4),colors=WHITE,linewidths=.95,
                         linestyles="solid",transform=tr,zorder=4)
        lines.set_path_effects([pe.Stroke(linewidth=1.65,foreground="#1a304a",alpha=.65),pe.Normal()])
        labels=ax.clabel(lines,inline=True,inline_spacing=5,fmt="%d",fontsize=7.8,colors=NAVY)
        for t in labels:
            t.set_fontweight("bold")
            t.set_bbox(dict(boxstyle="round,pad=.14",facecolor=WHITE,edgecolor="none",alpha=.97))
            t.set_zorder(5)
        for x,y,v,symbol in pressure_centres(lon,lat,p):
            ax.text(x,y,f"{symbol}\n{v:.0f}",transform=tr,ha="center",va="center",color="white",fontsize=13,
                    fontweight="bold",linespacing=.9,zorder=6,
                    path_effects=[pe.Stroke(linewidth=3,foreground=NAVY),pe.Normal()])
        ax.spines["geo"].set_edgecolor("#b6d3e6");ax.spines["geo"].set_linewidth(.8)
        # Exact fixed colorbar, including tails and under/overflow.
        cax=fig.add_axes([.896,.105,.023,.738])
        cb=fig.colorbar(shade,cax=cax,orientation="vertical",ticks=np.arange(460,617,12),extend="both")
        cb.ax.tick_params(colors=WHITE,labelsize=9,length=3,width=.7)
        cb.outline.set_edgecolor("#c8dcec");cb.outline.set_linewidth(.7)
        fig.text(.886,.869,"Z500 (dam)",color=WHITE,fontsize=11,fontweight="bold")
        # Header / footer; typography and position deliberately shared.
        fig.add_artist(Rectangle((.016,.944),.004,.034,transform=fig.transFigure,facecolor="#23c9fa",edgecolor="none"))
        fig.text(.028,.949,"KFS MÉTÉO",fontsize=22,color=WHITE,fontweight="bold")
        fig.text(.275,.958,"Z500 / Pression au sol",fontsize=17,color=WHITE,fontweight="bold")
        fig.text(.275,.932,"Géopotentiel 500 hPa (dam)  ·  Isobares MSLP (hPa)",fontsize=10,color="#bdd5e8")
        fig.text(.653,.958,model,fontsize=12,color=WHITE,fontweight="bold")
        fig.text(.653,.932,f"Run {run:%d/%m/%Y · %HZ}",fontsize=10,color="#bdd5e8")
        fig.add_artist(FancyBboxPatch((.866,.919),.119,.064,boxstyle="round,pad=.004,rounding_size=.008",transform=fig.transFigure,facecolor="#14375a",edgecolor="#40c5ef",linewidth=1))
        fig.text(.925,.951,"ÉCHÉANCE",color="#c5e1f3",ha="center",fontsize=8,fontweight="bold")
        fig.text(.925,.927,f"+{step} h",color=WHITE,ha="center",fontsize=18,fontweight="bold")
        fig.text(.015,.898,f"VALIDITÉ  {valid:%d/%m/%Y à %HZ}  ·  Atlantique Nord / Europe",fontsize=11,color=WHITE,fontweight="bold")
        fig.text(.016,.038,"KFS MÉTÉO  ·  CARTES MODÈLES",color=WHITE,fontsize=10,fontweight="bold")
        fig.text(.33,.038,f"Source : {source}  |  Isobares : 4 hPa  |  A / D : extrema locaux de pression",color="#c5dbea",fontsize=9)
        fig.text(.984,.038,"UTC",color="#44c9f7",fontsize=10,fontweight="bold",ha="right")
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
