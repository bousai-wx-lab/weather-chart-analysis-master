"""Source-bound JMA chart reader."""
import hashlib
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
import subprocess

import numpy as np
import native as a
from native import contains as contour_contains

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]


def high_rings(panel,k):
    l,t,r,b=panel['bounds'];w,h=r-l,b-t;total=2*(w+h)
    def edge(p):
        x,y=p;d,s=min([(abs(y-t),x-l),(abs(x-r),w+y-t),(abs(y-b),w+h+r-x),(abs(x-l),2*w+h+b-y)])
        assert d<=35,('Unresolved interior contour',k,p,d)
        return s
    def at(s):
        s%=total
        return [l+s,t]if s<=w else [r,t+s-w]if s<=w+h else [r-(s-w-h),b]if s<=2*w+h else [l,b-(s-2*w-h)]
    level=next(q for q in panel['equivalent_levels']if q['value_k']==k)
    rings=[]
    for ln in level['lines']:
        q=ln['points']
        if ln['closed']:rings.append(q);continue
        start,end=edge(q[-1]),edge(q[0])
        if end<=start:end+=total
        corners=sorted(s+i*total for s in [0,w,w+h,2*w+h]for i in [0,1]if start<s+i*total<end)
        rings.append(q+[at(start)]+[at(s)for s in corners]+[at(end)])
    refs=[(v['value_k'],ln['points'][round((len(ln['points'])-1)*f)])for v in panel['equivalent_levels']if v['value_k']!=k for ln in v['lines']for f in [.25,.5,.75]]
    same=sum((sum(contour_contains(q,p)for q in rings)%2==1)==(value>k)for value,p in refs)
    agreement=max(same,len(refs)-same)/len(refs)
    assert agreement>.9,('Unresolved warm-side topology',panel['forecast_hour'],k,agreement)
    if same<len(refs)/2:rings=[[[l,t],[r,t],[r,b],[l,b]]]+rings
    return {'threshold_k':k,'color_value_k':min(370,k+1.5),'rings':rings,'side_agreement':round(agreement,4)}


def infer_equivalent_order(groups,labels,interval,box,warm_points,cold_points=()):
    """Partition ascending native contours using their warm/cold topology.

    A same-temperature drawing run must separate all lower-temperature source
    contours from all higher-temperature contours. This tests whole regions,
    rather than assigning a wavy line from the nearest numeric label.
    """
    pinned={l['contour_group']:l['height_m'] for l in labels}
    if len(set(pinned.values()))<3:raise ValueError('Too few readable temperature levels')
    n=len(groups);left,top,right,bottom=box;w=right-left;h=bottom-top;perimeter=2*(w+h)
    def edge(p):
        x,y=p
        return min([(abs(y-top),x-left),(abs(x-right),w+y-top),(abs(y-bottom),w+h+right-x),(abs(x-left),2*w+h+bottom-y)])[1]
    def at(s):
        s%=perimeter
        return [left+s,top] if s<=w else [right,top+s-w] if s<=w+h else [right-(s-w-h),bottom] if s<=2*w+h else [left,bottom-(s-2*w-h)]
    probes=np.array([g['points'][round((len(g['points'])-1)*f)] for g in groups for f in (.25,.5,.75)]+list(warm_points)+list(cold_points))
    source_index=np.repeat(np.arange(n),3);masks=[];warm_islands=[];cold_islands=[]
    for g in groups:
        ring=g['points']
        warm_islands.append([math.dist(ring[0],ring[-1])<12 and contour_contains(ring,p) for p in warm_points])
        cold_islands.append([math.dist(ring[0],ring[-1])<12 and contour_contains(ring,p) for p in cold_points])
        if math.dist(ring[0],ring[-1])>=12:
            start,end=edge(ring[-1]),edge(ring[0])
            if end<=start:end+=perimeter
            corners=sorted(s+k*perimeter for s in [0,w,w+h,2*w+h] for k in [0,1] if start<s+k*perimeter<end)
            ring=ring+[at(start)]+[at(s) for s in corners]+[at(end)]
        hit=np.zeros(len(probes),dtype=bool);x,y=probes.T
        for a,b in zip(ring,ring[1:]+ring[:1]):
            if abs(b[1]-a[1])<1e-12:continue
            hit^=((a[1]>y)!=(b[1]>y))&(x<(b[0]-a[0])*(y-a[1])/(b[1]-a[1])+a[0])
        masks.append(hit)
    prefix=np.vstack([np.zeros(len(probes),dtype=bool),np.logical_xor.accumulate(masks,axis=0)])
    weights=np.repeat([min(2,max(.25,sum(math.dist(a,b) for a,b in zip(g['points'],g['points'][1:]))/150)) for g in groups],3)
    losses={}
    for a in range(n):
        for b in range(a,n):
            outside=(source_index<a)|(source_index>b);expected=source_index>b
            parity=prefix[b+1]^prefix[a];matches=parity[:n*3]==expected
            same=float(weights[outside&matches].sum());other=float(weights[outside&~matches].sum())
            # W identifies the warm side of an existing closed contour, but
            # supplies no numeric value. A separate 18 C island stays 18 C;
            # a nested warmer contour can resolve to 21 C.
            if warm_points:
                selected=np.any(warm_islands[a:b+1],axis=0)
                warm_parity=parity[n*3:n*3+len(warm_points)]
                same+=10*int(np.sum(selected&warm_parity));other+=10*int(np.sum(selected&~warm_parity))
            if cold_points:
                selected=np.any(cold_islands[a:b+1],axis=0);cold_parity=parity[n*3+len(warm_points):]
                same+=10*int(np.sum(selected&~cold_parity));other+=10*int(np.sum(selected&cold_parity))
            losses[a,b]=min(same,other)
    lo,hi=min(pinned.values()),max(pinned.values());best=None
    for start_value in range(lo-2*interval,lo+1,interval):
        states={0:(0,[])}
        for value in range(start_value,hi+15+interval+1,interval):
            new={}
            for a,(cost,assignments) in states.items():
                for b in range(a,n):
                    if any((groups[j]['width']==3.14)!=(value%15==0) for j in range(a,b+1)):continue
                    labels_here=[pinned[j] for j in range(a,b+1) if j in pinned]
                    if labels_here and any(v!=value for v in labels_here):continue
                    if any(v<value for j,v in pinned.items() if j>b):continue
                    score=cost+losses[a,b]*10+.1
                    if b+1 not in new or score<new[b+1][0]:new[b+1]=(score,assignments+[(a,b,value)])
            states=new
            if n in states and value>=hi and (best is None or states[n][0]<best[0]):best=states[n]
    if best is None:raise ValueError('No source-consistent temperature partition')
    score,blocks=best;curves=[]
    assigned={i:v for a,b,v in blocks for i in range(a,b+1)}
    for i,g in enumerate(groups):curves.append({'actual_height_m':assigned[i]})
    return curves,{'order_fit_cost':score,'label_matches':len(pinned),'assignment_status':'EXPERIMENTAL_UNVERIFIED'}


def decode(v,*,source=None,image=None):
    pg=v['pages'][0]
    src=source
    assert hashlib.sha256(src.read_bytes()).hexdigest()==v['source_sha256']
    assert hashlib.sha256((image or REPO/pg['image_path']).read_bytes()).hexdigest()==pg['image_sha256']
    ps=a.read_vectors(src,pg['width'],pg['height'])
    boxes=sorted([a.bounds(p['points'])for p in ps if len(p['points'])==5 and a.bounds(p['points'])[2]-a.bounds(p['points'])[0]>pg['width']*.3 and a.bounds(p['points'])[3]-a.bounds(p['points'])[1]>pg['height']*.25],key=lambda b:(round(b[1],1),b[0]))
    assert len(boxes)==4
    panels=[]
    for hour,b in zip([12,24,36,48],boxes):
        font=Counter(round(g['h'],2)for g in a.glyphs(ps)if g['width']==1.57 and a.inside(g['bounds'],b)).most_common(1)[0][0]
        labelbox=[b[0]-font*1.3,b[1]-font*1.3,b[2]+font*1.3,b[3]+font*1.3]
        labels=[l for l in a.numbers(ps,labelbox,font,1.57)if 260<=l['value']<=390 and l['value']%6==0]
        end=min(i for l in labels for i in l['paths'])
        coast_end=max(i for i,p in enumerate(ps[:end])if p['gray']==0 and p['pdf_width']==2.355 and a.inside(a.bounds(p['points']),b))
        raw=[(i,p)for i,p in enumerate(ps[:end])if i>coast_end and p['gray']==0 and p['pdf_width'] in (1.57,3.14) and a.inside(a.bounds(p['points']),b) and len(p['points'])>=2 and a.bounds(p['points'])!=b]
        # The contour label font differs from the native contour thickness.
        # Match each printed number to the source stroke family before joining.
        groups,bridges=a.join_fragments(raw,[])
        for l in labels:
            l['width']=3.14 if l['value']%15==0 else 1.57
            l['height_m']=l['value']
            pairs=[]
            for i,g in enumerate(groups):
                if g['width']!=l['width']:continue
                for j in range(i,len(groups)):
                    q=groups[j]
                    if q['width']!=g['width'] or (i!=j and min(abs(x-y)for x in g['paths']for y in q['paths'])!=1):continue
                    for e,f in ((0,-1),) if i==j else ((0,0),(0,-1),(-1,0),(-1,-1)):
                        u,z=g['points'][e],q['points'][f];gap=math.dist(u,z)
                        mid=[(x+y)/2 for x,y in zip(u,z)]
                        d=math.dist(mid,l['point'])
                        if font*.3<gap<font*4 and d<font*2 and max(math.dist(u,l['point']),math.dist(z,l['point']))<font*3:
                            pairs.append((d,i,e,j,f))
            if not pairs:continue
            d,i,e,j,f=min(pairs);g,q=groups[i],groups[j]
            u,z=g['points'][e],q['points'][f]
            bridges.append({'value_k':l['value'],'points':a.rounded([u,z])})
            if i==j:
                g['points'].append(g['points'][0]);g['labels'].append(l)
            else:
                pts=(g['points'][::-1]if e==0 else g['points'])+(q['points'][::-1]if f==-1 else q['points'])
                groups[i]={'paths':g['paths']+q['paths'],'points':pts,'width':g['width'],'labels':g['labels']+q['labels']+[l]};groups.pop(j)
        groups.sort(key=lambda g:min(g['paths']))
        anchors=[]
        for l in labels:
            joined=[i for i,g in enumerate(groups)if l in g['labels']]
            eligible=[(0 if l in g['labels'] else a.segment_distance(l['point'],g['points']),i)for i,g in enumerate(groups)if g['width']==l['width'] and (not joined or i in joined)]
            d,i=min(eligible);assert d<font*1.4,(hour,l['value'],d)
            anchors.append({**l,'contour_group':i})
        curves,diag=infer_equivalent_order(groups,anchors,3,b,())
        levels=defaultdict(list)
        for g,c in zip(groups,curves):
            levels[c['actual_height_m']].append({'points':a.rounded(g['points']),'closed':math.dist(g['points'][0],g['points'][-1])<.1,'source_paths':g['paths']})
        panel={'pressure_hpa':850,'forecast_hour':hour,'bounds':[round(q,2)for q in b],'levels':[],'troughs':[],'ridges':[],
               'equivalent_levels':[{'value_k':k,'lines':ls}for k,ls in sorted(levels.items())],
               'equivalent_trace':{'method':'native_solid_contours','interval_k':3,'label_interval_k':6,'labels':[{'value_k':l['value'],'point':a.rounded([l['point']])[0]}for l in labels],
                  'labels_read':len(labels),'source_contours':len(groups),'label_bridges':bridges,'order_fit_cost':diag['order_fit_cost']}}
        print(v['id'],hour,'raw',len(raw),'groups',len(groups),'fit',round(diag['order_fit_cost'],2),'levels',[(k,len(ls))for k,ls in sorted(levels.items())],flush=True)
        panel['equivalent_bands']=[high_rings(panel,k)for k in sorted(levels)]
        panels.append(panel)
    return {'schema_version':1,'status':'EXPERIMENTAL_UNVERIFIED','operationally_approved':False,'reference_axes_used':False,'product':'FXJP854','variant':v['id'],
            'equivalent_temperature':True,'unit':'K','range_k':[260,370],'source_sha256':v['source_sha256'],'image_sha256':pg['image_sha256'],'width':pg['width'],'height':pg['height'],'panels':panels,'symbols':[]}
