"""Shade the printed FEFE19 precipitation stipple and H/L outlines."""
import numpy as np
from PIL import Image
from scipy import ndimage as nd
from scipy.signal import fftconvolve

RED=(220,38,38,255)
BLUE=(37,99,235,255)


def rain(gray,frames):
    out=np.zeros((*gray.shape,4),np.uint8);reports=[]
    for panel in frames:
        x,y,r,b=panel['bounds'];ink=gray[y:b,x:r]<128
        labels,_=nd.label(ink);sizes=np.bincount(labels.ravel());dots=(sizes[labels]>=3)&(sizes[labels]<=22)
        density=nd.uniform_filter(dots.astype(float),31)*961;dots &= density>32
        faces,count=nd.label(~(ink&~dots));totals=np.bincount(faces[dots],minlength=count+1);area=np.bincount(faces.ravel(),minlength=count+1)
        nearest=nd.distance_transform_edt(~dots);maxdist=nd.maximum(nearest,faces,index=np.arange(count+1))
        keep=(totals>=3)&(totals/np.maximum(area,1)>.01)&(maxdist<40);keep[0]=False
        mask=keep[faces];mask |= nd.binary_dilation(mask,iterations=1)&ink
        out[y:b,x:r][mask]=(95,177,237,100)
        reports.append(dict(bounds=panel['bounds'],area=int(mask.sum()),source_point_pixels=int(dots.sum()),colored_point_fraction=float(mask[dots].mean()) if dots.any() else 1))
    return out,reports


def hollow_symbols(gray,frames,projection,narrow_only=False,existing=None):
    """Match outline H/L, their white interiors and the map's text angle."""
    out=np.zeros((*gray.shape,4),np.uint8) if existing is None else existing[0].copy();records=[] if existing is None else list(existing[1])
    normal=[(h,w,s,.5) for h in [30,32,34,36,38,40,42] for w in [24,26,28,30] for s in [8,9,10] if s<=w*.34]
    narrow=[(h,w,s,.5) for h in [38,40,42,44] for w in [20,22] for s in [6,7] if s<=w*.34]
    extra=[(h,w,s,.5) for h in [30,34,38,42] for w in [22,26,30] for s in [7,8,9] if s<=w*.37]
    extra += [(h,w,s,.53) for h in [44,46] for w in [22,24] for s in [7,8] if s<=w*.37]
    for panel in frames:
        x,y,r,b=panel['bounds'];native=gray[y:b,x:r]<128
        holes=nd.binary_fill_holes(native)&~native;labels,_=nd.label(holes);sizes=np.bincount(labels.ravel())
        holes &= (sizes[labels]>12)&(sizes[labels]<800)
        pole=np.r_[projection['pole'],1] @ np.array(panel['matrix'])
        passes=[(False,['L'],narrow)] if narrow_only else [(False,['L','H'],normal),(True,['H'],extra),(False,['L'],narrow)]
        for partial,letters,fonts in passes:
            crowded=fonts is narrow
            pad=48 if partial else 0;ink=np.pad(native,pad);valid=np.pad(np.ones(native.shape,bool),pad);hm=np.pad(holes,pad);lm=np.pad(labels,pad);candidates=[]
            for letter in letters:
                for h,w,stem,bar in fonts:
                    base=np.zeros((h,w),bool);base[:,:stem]=True
                    if letter=='L':base[-stem:]=True
                    else:
                        base[:,-stem:]=True;row=round(h*bar)-stem//2;base[row:row+stem]=True
                    border=base&~nd.binary_erosion(base,iterations=2)
                    angles=range(-50 if partial else -45,51 if partial else 46,2 if h>=44 else 5)
                    if crowded:angles=sorted(set(angles)|set(range(-45,46,2)))
                    for angle in angles:
                        t=np.array(Image.fromarray(base).rotate(angle,expand=True));bo=np.array(Image.fromarray(border).rotate(angle,expand=True));inner=t&~bo
                        if partial:
                            vb=np.maximum(fftconvolve(valid.astype(float),bo[::-1,::-1].astype(float),'valid'),1)
                            vi=np.maximum(fftconvolve(valid.astype(float),inner[::-1,::-1].astype(float),'valid'),1)
                        else:vb=bo.sum();vi=inner.sum()
                        fg=fftconvolve(ink.astype(float),bo[::-1,::-1].astype(float),'valid')/vb
                        white=fftconvolve((valid&~ink).astype(float),inner[::-1,::-1].astype(float),'valid')/vi
                        hc=fftconvolve(hm.astype(float),inner[::-1,::-1].astype(float),'valid')/vi
                        check=(fg>(.8 if partial else .78))&(white>(.6 if partial else .5))&(hc>(.7 if partial else .6))&(fg+white+hc>=(2.24 if partial else 2.13))
                        if crowded:check &= (fg>.78)&(white>.65)&(hc>.6)&(fg+white+hc>=2.2)
                        if partial:check &= (vb>=bo.sum()*.6)&(vi>=inner.sum()*.6)
                        yy,xx=np.where(check)
                        for iy,ix in zip(yy,xx):
                            expected=np.rad2deg(np.arctan2(x+ix-pad+t.shape[1]/2-pole[0],y+iy-pad+t.shape[0]/2-pole[1]))
                            if abs(angle-expected)>(12 if partial else 9):continue
                            candidates.append((float(fg[iy,ix]+white[iy,ix]+hc[iy,ix]),letter,int(ix),int(iy),t,bo,angle,h,w,stem,bar))
            for score,letter,ix,iy,t,bo,angle,h,w,stem,bar in sorted(candidates,key=lambda c:-c[0]):
                ht,wt=t.shape;ax=x+ix-pad;ay=y+iy-pad
                if any(abs(ax-a['bounds'][0])<wt and abs(ay-a['bounds'][1])<ht for a in records):continue
                inner=t&~bo;ls=lm[iy:iy+ht,ix:ix+wt];ids=np.unique(ls[inner]);ids=ids[(ids>0)&(sizes[ids]<800)]
                selected=np.isin(ls,ids)&hm[iy:iy+ht,ix:ix+wt];total=sum(sizes[k]for k in ids)
                source_crop=ink[iy:iy+ht,ix:ix+wt]
                source_holes=hm[iy:iy+ht,ix:ix+wt]
                tight_crowded=crowded and source_crop[bo].mean()>.8 and source_holes[inner].mean()>.65
                if not partial and (not total or selected.sum()/total<.9 or np.count_nonzero(selected&inner)/max(1,np.count_nonzero(selected|inner))<(.5 if tight_crowded else .55)):continue
                # Extend through the native white aperture to include outline
                # pixels missed by the ideal font's one-pixel printing phase.
                paint=t|(nd.binary_dilation(selected,iterations=2)&nd.binary_dilation(t,iterations=3))
                paint &= valid[iy:iy+ht,ix:ix+wt]
                yy,xx=np.where(paint);out[ay+yy,ax+xx]=RED if letter=='L' else BLUE
                records.append(dict(letter=letter,bounds=[max(ax,x),max(ay,y),min(ax+wt,r),min(ay+ht,b)],score=round(score,6),angle=angle,font=[h,w,stem,bar],clipped=bool(ax<x or ay<y or ax+wt>r or ay+ht>b)))
        print('HOLLOW_GLYPH_FRAME',panel['bounds'],sum(1 for a in records if x<=a['bounds'][0]<r and y<=a['bounds'][1]<b),flush=True)
    # Grow once through adjacent native stroke pixels, including the font's
    # one-pixel printing phase, after recognition has fixed all identities.
    opaque=out[:,:,3]>0;grown=nd.binary_dilation(opaque,iterations=1)&(gray<128)&~opaque
    for color in [RED,BLUE]:
        seeds=np.all(out==color,axis=2);out[nd.binary_dilation(seeds,iterations=1)&grown]=color
    return out,records
