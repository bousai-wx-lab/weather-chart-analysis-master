"""Source-bound JMA chart reader."""
import hashlib
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
import subprocess

import numpy as np
import native as a

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]


PRODUCTS={'FXFE502':[12,24,12,24],'FXFE504':[36,48,36,48],'FXFE507':[72,72]}


def frames(paths,w,h):
    return sorted([a.bounds(p['points']) for p in paths if len(p['points'])==5
        and a.bounds(p['points'])[2]-a.bounds(p['points'])[0]>w*.3
        and a.bounds(p['points'])[3]-a.bounds(p['points'])[1]>h*.25
        and len(set(round(q[0],1) for q in p['points']))==2],key=lambda b:(round(b[1],1),b[0]))


def rain_groups(paths,b,font):
    labels=a.numbers(paths,b,font,1.57)
    numeric={g['stroke'] for g in a.glyphs(paths)}
    lengths={i:sum(math.dist(x,y) for x,y in zip(p['points'],p['points'][1:]))
        for i,p in enumerate(paths) if p['gray']==0 and p['pdf_width']==1.57 and a.inside(a.bounds(p['points']),b)}
    hist=Counter(round(v,1) for i,v in lengths.items() if i not in numeric and v<font*.6)
    # The rain's native short dashed stroke is 2/7 of the numeric font.
    # Coastlines and wind barbs have different stroke lengths and are excluded.
    families=[round(font*2/7,1)]
    groups=[];q=[];ids=[];family=None
    def finish():
        nonlocal q,ids,family
        if len(ids)>=2 or (len(q)>2 and math.dist(q[0],q[-1])<.05):groups.append({'points':q,'paths':ids,'dash':family})
        q=[];ids=[];family=None
    for i,size in lengths.items():
        if len(ids)>=2 and math.dist(q[0],q[-1])<.05:finish()
        native=paths[i]['points']
        if i not in numeric and len(native)>2 and math.dist(native[0],native[-1])<.05 and size<families[0]+.16:
            finish();groups.append({'points':native,'paths':[i],'dash':families[0]});continue
        if i in numeric or size<font*.04:continue
        f=next((v for v in families if abs(size-v)<.16),None)
        if f is None:
            if q and size<families[0] and math.dist(q[-1],paths[i]['points'][0])<font*.57:
                q+=paths[i]['points'];ids.append(i)
            elif size>max(families)*1.1:finish()
            continue
        p=paths[i]['points']
        if q and math.dist(q[-1],p[0])>font*.57:
            mid=[(x+y)/2 for x,y in zip(q[-1],p[0])]
            bridge=math.dist(q[-1],p[0])<font*2.5 and any(l['value']==0 and math.dist(mid,l['point'])<font for l in labels)
            if not bridge:finish()
        q+=p;ids.append(i);family=f
    finish()
    # A labelled zero can split a contour into adjacent source-order runs.
    for j in range(len(groups)-1,0,-1):
        x,y=groups[j-1],groups[j];mid=[(u+v)/2 for u,v in zip(x['points'][-1],y['points'][0])]
        if math.dist(x['points'][-1],y['points'][0])<font*2.5 and any(l['value']==0 and math.dist(mid,l['point'])<font for l in labels):
            x['points']+=y['points'];x['paths']+=y['paths'];groups.pop(j)
    return groups,labels,families


RAIN_COLORS=['#bceefa','#91dbf4','#60c2eb','#329fdc','#147fc0','#0861a8']


def distance(q,p):
    return a.segment_distance(p,q)


def rain_bands(paths,b,font):
    groups,labels,_=rain_groups(paths,b,font)
    maxima=[]
    for label in labels:
        if label['value']<=0:continue
        point=None
        for i in range(max(label['paths'])+1,max(label['paths'])+9):
            if i+1>=len(paths):break
            strokes=paths[i:i+2]
            if not all(p['gray']==0 and p['pdf_width']==1.57 and len(p['points'])==2 for p in strokes):continue
            centers=[[(x+y)/2 for x,y in zip(p['points'][0],p['points'][1])] for p in strokes]
            if math.dist(*centers)<.1 and label['bounds'][1]-font<centers[0][1]<label['bounds'][1] and abs(centers[0][0]-label['point'][0])<font:
                point=centers[0];break
        if point is not None:maxima.append({'amount_mm':label['value'],'point':point})
    # Every printed 0 belongs to the native zero contour, not the next nested
    # 10-mm contour. All zero contours are emitted before the higher levels.
    zero_groups=[]
    for label in labels:
        if label['value']!=0:continue
        nearest=min(groups,key=lambda g:distance(g['points'],label['point']))
        if distance(nearest['points'],label['point'])<font*.9:zero_groups.append(nearest)
    zero_end=max(g['paths'][-1] for g in zero_groups)
    # Some very small zero loops omit the numeral. They still precede the
    # source's restart of the contour scan for the 10-mm level.
    for i,g in enumerate(groups[1:],1):
        if g['paths'][0]>zero_end and a.bounds(groups[i-1]['points'])[1]-a.bounds(g['points'])[1]>font*10:
            zero_end=groups[i-1]['paths'][-1];break
    l,t,r,z=b;perimeter=2*(r-l+z-t)
    def edge(p):
        x,y=p;d,s=min([(abs(y-t),x-l),(abs(x-r),r-l+y-t),(abs(y-z),r-l+z-t+r-x),(abs(x-l),2*(r-l)+2*(z-t)-y+t)])
        return s if d<font*.3 else None
    def corner(s):
        s%=perimeter
        if s<=r-l:return [l+s,t]
        s-=r-l
        if s<=z-t:return [r,t+s]
        s-=z-t
        if s<=r-l:return [r-s,z]
        return [l,z-(s-r+l)]
    rings=[];trace=[];native_level=0;previous_y=None
    for g in groups:
        y=a.bounds(g['points'])[1]
        if g['paths'][0]>zero_end:
            if native_level==0:native_level=10
            elif previous_y is not None and previous_y-y>font*10:native_level+=10
        previous_y=y
        q=g['points'];polys=[]
        if math.dist(q[0],q[-1])<font*.6:polys=[q]
        else:
            u,v=edge(q[0]),edge(q[-1])
            if u is None or v is None:continue
            corners=[0,r-l,r-l+z-t,2*(r-l)+z-t]
            for start,end,line in [(v,u,q),(u,v,list(reversed(q)))]:
                if end<=start:end+=perimeter
                mids=sorted(c+k*perimeter for c in corners for k in [0,1] if start<c+k*perimeter<end)
                polys.append(line+[corner(c) for c in mids]+[corner(end)])
        if len(polys)==2:
            def score(poly):
                area=abs(sum(x[0]*y[1]-y[0]*x[1] for x,y in zip(poly,poly[1:]+poly[:1])))/2
                return area
            poly=min(polys,key=score)
        else:poly=polys[0]
        threshold=native_level
        assert threshold<=50,(threshold,g['paths'][0])
        poly=[[round(max(l,min(r,x)),2),round(max(t,min(z,y)),2)] for x,y in poly]
        trace.append({'threshold':threshold,'points':poly,'source_paths':g['paths']})
    for threshold,color in zip(range(0,60,10),RAIN_COLORS):
        band=[g['points'] for g in trace if g['threshold']==threshold]
        if band:rings.append({'threshold':threshold,'rings':band,'color':color})
    return rings,{'method':'native_short_dash_contours','interval_mm':10,'maximum_contour_mm':50,
                  'zero_contour_last_source_path':zero_end,'contours':trace,'maxima':maxima}


def decode(product,variant,*,source=None,image=None):
    page=variant['pages'][0];w,h=page['width'],page['height'];source=source
    assert hashlib.sha256(source.read_bytes()).hexdigest()==variant['source_sha256']
    assert hashlib.sha256((image or REPO/page['image_path']).read_bytes()).hexdigest()==page['image_sha256']
    raw=a.read_vectors(source,w,h);boxes=frames(raw,w,h);hours=PRODUCTS[product['code']]
    assert len(boxes)==len(hours)
    factor=1 if len(boxes)==2 else 34.83/18.24
    norm=[{**p,'points':[[x*factor,y*factor]for x,y in p['points']],'width_px':p['width_px']*factor}for p in raw]
    normboxes=[[x*factor for x in b]for b in boxes]
    stampids=[i for i,p in enumerate(norm)if p['pdf_width']==3.14]
    stamps,_=a.symbols([norm[i]for i in stampids],normboxes)
    for stamp in stamps:
        stamp['bounds']=[round(x/factor,2)for x in stamp['bounds']]
        for stroke in stamp['strokes']:
            stroke['points']=[[round(x/factor,2),round(y/factor,2)]for x,y in stroke['points']];stroke['width_px']/=factor
    panels=[]
    for i,b in enumerate(boxes):
        upper=i<len(boxes)//2
        panel={'pressure_hpa':500 if upper else 0,'forecast_hour':hours[i],'bounds':[round(x,2)for x in b],'levels':[],'troughs':[],'ridges':[]}
        if upper:
            panel['positive_vorticity_rectangles']=[[round(x/factor,2)for x in r]for r in a.hatch(norm,normboxes[i])]
            assert panel['positive_vorticity_rectangles']
        else:
            font=14.59 if len(boxes)==4 else 27.86
            bands,trace=rain_bands(raw,b,font)
            period=24 if product['code']=='FXFE507' else 12
            panel.update(precipitation_bands=bands,precipitation_trace=trace,precipitation_unit='mm',accumulation_hours=period,
                         accumulation_start_hour=hours[i]-period,accumulation_end_hour=hours[i])
        panels.append(panel)
    return {'schema_version':1,'status':'EXPERIMENTAL_UNVERIFIED','operationally_approved':False,'reference_axes_used':False,
            'surface_forecast':True,'product':product['code'],'variant':variant['id'],'source_sha256':variant['source_sha256'],
            'image_sha256':page['image_sha256'],'width':w,'height':h,'panels':panels,'symbols':stamps}
