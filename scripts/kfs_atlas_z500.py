#!/usr/bin/env python3
"""KFS atlas Z500 v8 — same scientific scale, geographic domain and labels for all models."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import numpy as np
import matplotlib.pyplot as plt
import matplotlib.patheffects as pe
from matplotlib.colors import LinearSegmentedColormap, BoundaryNorm
import cartopy.crs as ccrs
import cartopy.feature as cf

STYLE_VERSION="kfs-z500-v9"
EXTENT=(-65,40,30,85)
NAVY="#0b2444"
WHITE="#f4f8ff"
LEVELS=np.arange(452,617,2)
# Fixed levels in dam; never autoscale by run, model or lead.
ANCHORS=[(452,"#290039"),(480,"#79009f"),(496,"#bd20ff"),(508,"#4b08e2"),
         (520,"#0526e4"),(532,"#0066ff"),(540,"#00c6ff"),(548,"#00efd4"),
         (556,"#08d263"),(564,"#8af522"),(572,"#fff000"),(580,"#ffb000"),
         (588,"#ff6600"),(596,"#ee271b"),(604,"#b90021"),(616,"#590019")]
CMAP=LinearSegmentedColormap.from_list("kfs_atlas_z500_v8",[(float(v-452)/164,c) for v,c in ANCHORS],N=256)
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
    fig=plt.figure(figsize=(14,8.15),dpi=155,facecolor="#071321")
    fig._kfs_full_bleed=True
    try:
        # Keep the existing Europe/Atlantic geographic domain and projection.
        ax=fig.add_axes([0,.10,1,.90],projection=ccrs.PlateCarree())
        ax.set_extent(EXTENT,crs=ccrs.PlateCarree())
        ax.set_facecolor("#dceaf3")
        tr=ccrs.PlateCarree()
        shade=ax.contourf(lon,lat,z,levels=LEVELS,cmap=CMAP,norm=NORM,extend="both",transform=tr,zorder=1)
        ax.coastlines("50m",linewidth=1.05,color="#090909",zorder=3)
        ax.add_feature(cf.BORDERS.with_scale("50m"),linewidth=.90,edgecolor="#090909",zorder=3)
        lines=ax.contour(lon,lat,p,levels=np.arange(916,1085,4),colors="#FFFFFF",linewidths=2.0,
                         linestyles="solid",transform=tr,zorder=4)
        labels=ax.clabel(lines,inline=True,inline_spacing=3,fmt="%d",fontsize=9.0,colors="#FFFFFF")
        for t in labels:
            t.set_fontweight("bold")
            t.set_path_effects([pe.Stroke(linewidth=2.2,foreground="#111111"),pe.Normal()])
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
        ax.text(.014,.979,date_label,transform=ax.transAxes,ha="left",va="top",
                color="#FFFFFF",fontsize=15,fontfamily="DejaVu Sans Mono",fontweight="bold",zorder=10,
                bbox=dict(facecolor="#080f18",edgecolor="none",pad=3,alpha=.88))
        ax.text(.014,.927,f"{local:%H:%M} locale",transform=ax.transAxes,ha="left",va="top",
                color="#FFFFFF",fontsize=21,fontfamily="DejaVu Sans Mono",fontweight="bold",zorder=10,
                bbox=dict(facecolor="#080f18",edgecolor="none",pad=3,alpha=.88))
        ax.text(.986,.979,f"{model}  ·  Run {run:%d/%m/%Y} à {run:%HZ}  ·  +{step} h",
                transform=ax.transAxes,ha="right",va="top",color="white",fontsize=12,
                fontfamily="DejaVu Sans Mono",fontweight="bold",zorder=10,bbox=dict(facecolor="#080f18",edgecolor="none",pad=6,alpha=.92))
        # Compact footer: title, source and a fixed, finely graduated color scale.
        fig.text(.014,.066,"KFS MÉTÉO",color="white",fontsize=17,fontweight="bold")
        fig.text(.014,.035,"Z500 (dam) / Pression (hPa)",color="white",fontsize=9.5,fontweight="bold")
        fig.text(.014,.013,f"+{step} h  ·  Isobares : 4 hPa",color="#cadbea",fontsize=8)
        cax=fig.add_axes([.29,.043,.685,.032])
        cb=fig.colorbar(shade,cax=cax,orientation="horizontal",
                        ticks=np.arange(452,617,4),extend="both",drawedges=True)
        cb.dividers.set_color((0,0,0,.24))
        cb.dividers.set_linewidth(.25)
        cb.ax.tick_params(colors=WHITE,labelsize=6.5,length=2,width=.5,pad=1)
        cb.outline.set_edgecolor("#e6edf7");cb.outline.set_linewidth(.8)
        fig.text(.975,.011,f"Source : {source}",ha="right",color="#cadbea",fontsize=8)
        return fig
    except Exception:
        plt.close(fig)
        raise



def atlas_field_canvas(extent=EXTENT):
    """Same full-width map as Z500, with neutral dry-area backgrounds."""
    fig=plt.figure(figsize=(14,8.15),dpi=155,facecolor="#071321")
    fig._kfs_full_bleed=True
    ax=fig.add_axes([0,.12,1,.88],projection=ccrs.PlateCarree())
    ax.set_extent(extent,crs=ccrs.PlateCarree())
    ax.add_feature(cf.LAND.with_scale("50m"),facecolor="#f0f0f0",zorder=0)
    ax.add_feature(cf.OCEAN.with_scale("50m"),facecolor="#dceaf3",zorder=0)
    ax.coastlines("50m",linewidth=1.05,color="#090909",zorder=3)
    ax.add_feature(cf.BORDERS.with_scale("50m"),linewidth=.90,edgecolor="#090909",zorder=3)
    ax.spines["geo"].set_visible(False)
    return fig,ax


def atlas_field_finish(fig,ax,shade,model,run,step,label,source,notes=(),ticks=None,extend=None):
    """Shared editorial frame; the caller owns all units, thresholds and data."""
    if isinstance(run,str):
        run=datetime.fromisoformat(run.replace("Z","+00:00"))
    if run.tzinfo is None:
        run=run.replace(tzinfo=timezone.utc)
    run=run.astimezone(timezone.utc)
    local=(run+timedelta(hours=step)).astimezone(ZoneInfo("Europe/Paris"))
    days=("Lundi","Mardi","Mercredi","Jeudi","Vendredi","Samedi","Dimanche")
    months=("janvier","février","mars","avril","mai","juin","juillet","août","septembre","octobre","novembre","décembre")
    box=dict(facecolor="#080f18",edgecolor="none",pad=3,alpha=.88)
    date=f"{days[local.weekday()]} {local.day} {months[local.month-1]} {local.year}"
    ax.text(.014,.979,date,transform=ax.transAxes,ha="left",va="top",color="white",fontsize=15,
            fontfamily="DejaVu Sans Mono",fontweight="bold",zorder=10,bbox=box)
    ax.text(.014,.927,f"{local:%H:%M} locale",transform=ax.transAxes,ha="left",va="top",color="white",fontsize=21,
            fontfamily="DejaVu Sans Mono",fontweight="bold",zorder=10,bbox=box)
    ax.text(.986,.979,f"{model}  ·  Run {run:%d/%m/%Y} à {run:%HZ}  ·  +{step} h",
            transform=ax.transAxes,ha="right",va="top",color="white",fontsize=12,
            fontfamily="DejaVu Sans Mono",fontweight="bold",zorder=10,bbox=box)
    fig.text(.014,.085,"KFS MÉTÉO",color="white",fontsize=17,fontweight="bold")
    fig.text(.014,.058,label,color="white",fontsize=10,fontweight="bold")
    fig.text(.014,.038,f"+{step} h  ·  {source}",color="#cadbea",fontsize=8)
    cax=fig.add_axes([.43,.063,.545,.023])
    kw={"orientation":"horizontal","drawedges":True}
    if ticks is not None: kw["ticks"]=ticks
    if extend is not None: kw["extend"]=extend
    cb=fig.colorbar(shade,cax=cax,**kw)
    cb.dividers.set_color((0,0,0,.24))
    cb.dividers.set_linewidth(.25)
    cb.ax.tick_params(colors=WHITE,labelsize=8,length=2,width=.5,pad=1)
    cb.outline.set_edgecolor("#e6edf7")
    for i,note in enumerate(notes[:2]):
        fig.text(.014,.019-i*.013,note,color="#cadbea",fontsize=8)
    return fig


def style_atlas_frame(fig):
    """Unify legacy frames without overriding the shared full-bleed atlas."""
    if getattr(fig,"_kfs_full_bleed",False):
        return fig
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
