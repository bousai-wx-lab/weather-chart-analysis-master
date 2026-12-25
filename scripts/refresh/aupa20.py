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

from fxjp import high_rings


def source_symbols(paths,boxes):
    templates={'L':[[0,0],[0,1],[1,1]],'W':[[0,0],[0,1],[.5,3/7],[1,1],[1,0]],'C':[[1,6/7],[.75,1],[.25,1],[0,6/7],[0,1/7],[.25,0],[.75,0],[1,1/7]],'D':[[0,0],[0,1],[.5,1],[1,6/7],[1,1/7],[.5,0],[0,0]]}
    out=[]; used=set()
    for i,p in enumerate(paths):
        if p['gray']!=0:continue
        b=a.bounds(p['points']);height=b[3]-b[1];width=b[2]-b[0]
        if not 16<height<37 or not any(a.inside(b,box) for box in boxes):continue
        letter=None;st=[p];ids=[i]
        if len(p['points'])<12 and width>0:
            q=np.array(p['points'])-b[:2];q/=np.array([width,height])
            for l,t in templates.items():
                if q.shape==np.shape(t) and np.max(abs(q-np.array(t)))<.005:letter=l;break
        if not letter and len(p['points'])==2 and i+2<len(paths):
            s=paths[i:i+3];bb=a.bounds([q for z in s for q in z['points']]);hh=bb[3]-bb[1]
            if all(z['gray']==0 and len(z['points'])==2 for z in s) and abs((bb[2]-bb[0])/hh-4/7)<.003:
                if sum(abs(z['points'][0][0]-z['points'][1][0])<.02 for z in s)==2 and sum(abs(z['points'][0][1]-z['points'][1][1])<.02 for z in s)==1:
                    letter='H';st=s;ids=[i,i+1,i+2];b=bb
        if letter and not any(j in used for j in ids):
            used.update(ids);out.append({'letter':letter,'bounds':a.rounded([b[:2],b[2:]])[0]+a.rounded([b[:2],b[2:]])[1],'strokes':[{'points':a.rounded(z['points']),'width_px':z['width_px']} for z in st]})
    return out,used


def infer_aupa_order(groups,labels,interval,box,warm_points,cold_points=(),masks=(), minimum_pins=3):
    """Partition ascending native contours using their warm/cold topology.

    A same-temperature drawing run must separate all lower-temperature source
    contours from all higher-temperature contours. This tests whole regions,
    rather than assigning a wavy line from the nearest numeric label.
    """
    inside_mask=lambda p,b:b[0]-2<=p[0]<=b[2]+2 and b[1]-2<=p[1]<=b[3]+2
    pinned={l['contour_group']:l['height_m'] for l in labels}
    if len(set(pinned.values()))<minimum_pins:raise ValueError('Too few readable temperature levels')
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
    valid=np.array([min(abs(p[0]-left),abs(p[0]-right),abs(p[1]-top),abs(p[1]-bottom))>12 and not any(inside_mask(p,box)for box in masks)for p in probes[:n*3]])
    resolved=np.repeat([max(max(q[0]for q in g['points'])-min(q[0]for q in g['points']),max(q[1]for q in g['points'])-min(q[1]for q in g['points']))>10 for g in groups],3)
    losses={}
    for a in range(n):
        for b in range(a,n):
            outside=((source_index<a)|(source_index>b))&valid&resolved;expected=source_index>b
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
        for value in range(start_value,hi+interval+1,interval):
            new={}
            for a,(cost,assignments) in states.items():
                for b in range(a,n):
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


def contours(ps,box,labels,style,start,end,step,masks,label_offset_ratio=1.5,save_review=True):
    numeric={i for l in labels for i in l['paths']}
    raw=[]; histogram=Counter()
    for i,p in enumerate(ps):
        if not start<=i<end or p['pdf_width']!=style or p['gray']!=0 or not a.inside(a.bounds(p['points']),box):continue
        length=sum(math.dist(x,y)for x,y in zip(p['points'],p['points'][1:]))
        if i in numeric or any(min(l['paths'])-1<=i<=max(l['paths'])+1 and a.inside(a.bounds(p['points']),l['bounds'],.3)for l in labels):continue
        if length<20:histogram[round(length,1)]+=1
        raw.append((i,p,length))
    dash=histogram.most_common(1)[0][0];font=labels[0]['bounds'][3]-labels[0]['bounds'][1]
    print('dash',style,start,end,dash,histogram.most_common(4),flush=True)
    raw=[(i,p)for i,p,z in raw if z<=dash*1.1]
    groups=[];q=[];ids=[];stamps=[]
    def finish():
        nonlocal q,ids,stamps
        if len(ids)>=3:groups.append({'points':q,'paths':ids,'labels':stamps,'width':style})
        q=[];ids=[];stamps=[]
    for i,p in raw:
        points=p['points'];label=None
        if q:
            gap=math.dist(q[-1],points[0])
            if gap>dash*1.2:
                choices=[l for l in labels if ids[-1]<min(l['paths']) and max(l['paths'])<i and max(math.dist(q[-1],l['point']),math.dist(points[0],l['point']))<font*3.5 and a.segment_distance(l['point'],[q[-1],points[0]])<font*label_offset_ratio and gap<font*4.5]
                if choices:label=min(choices,key=lambda l:a.segment_distance(l['point'],[q[-1],points[0]]))
                else:finish()
            if q and label:stamps.append(label)
        q+=points;ids.append(i)
    finish()
    for l in labels:
        near=[(a.segment_distance(l['point'],g['points']),j)for j,g in enumerate(groups)if min(g['paths'])<=min(l['paths'])<=max(g['paths']) or abs(min(l['paths'])-max(g['paths']))<5]
        if near:
            d,j=min(near)
            if d<font*2 and l not in groups[j]['labels']:groups[j]['labels'].append(l)
    anchors=[]
    for j,g in enumerate(groups):
        assert len({l['value']for l in g['labels']})<=1,('conflict',j)
        anchors +=[{**l,'height_m':l['value'],'contour_group':j}for l in g['labels']]
    print('groups',len(groups),'pins',[(l['contour_group'],l['value'])for l in anchors],flush=True)
    inference=[]
    for g in groups:
        pts=g['points'][:]
        hit=lambda p:next((b for b in masks if a.inside([*p,*p],b,1)),None)
        first,last=hit(pts[0]),hit(pts[-1])
        if first is not None and first==last:pts.append(pts[0])
        else:
            if first is not None:pts.insert(0,[pts[0][0],box[1]if first[1]==box[1]else box[3]])
            if last is not None:pts.append([pts[-1][0],box[1]if last[1]==box[1]else box[3]])
        inference.append({**g,'points':pts})
    curves,diag=infer_aupa_order(inference,anchors,step,box,(),masks=masks)
    print('fit',diag,flush=True)
    if save_review:
        (HERE/('wind-groups.json'if step==20 else'pressure-groups.json')).write_text(json.dumps({'groups':groups,'curves':curves,'box':box,'labels':labels}))
    levels=defaultdict(list)
    for g,c in zip(groups,curves):
        pts=g['points'];closed=math.dist(pts[0],pts[-1])<=dash*1.2
        levels[c['actual_height_m']].append({'points':a.rounded(pts),'closed':closed,'source_paths':g['paths']})
    return [{'value_k':v,'lines':ls}for v,ls in sorted(levels.items())],diag,groups


def decode(v,*,source=None,image=None,save_review=True,temperature_only=False):
    pg=v['pages'][0];src=source
    assert hashlib.sha256(src.read_bytes()).hexdigest()==v['source_sha256']
    assert hashlib.sha256((image or REPO/pg['image_path']).read_bytes()).hexdigest()==pg['image_sha256']
    ps=a.read_vectors(src,pg['width'],pg['height']);box=a.frames(ps,pg['width'],pg['height'])[0]
    legends=[a.bounds(p['points'])for p in ps if len(p['points'])==5 and 250<a.bounds(p['points'])[2]-a.bounds(p['points'])[0]<300 and 100<a.bounds(p['points'])[3]-a.bounds(p['points'])[1]<140]
    number=lambda font,width:[l for l in a.numbers(ps,box,font,width)if not any(a.inside(l['bounds'],b)for b in legends)]
    winds=[l for l in number(24.75,1.57)if 20<=l['value']<=160 and l['value']%20==0]
    heights=[l for l in number(24.75,3.14)if l['value']>500]
    pressures=[l for l in number(20.63,2.355)if 100<=l['value']<=500 and l['value']%100==0]
    temp_numbers=[l for l in number(9.9,1.57)if -84<=l['value']<=-12 and l['value']%6==0]
    if temperature_only:
        # Print these native temperature glyphs even when the tropopause
        # contour partition fails. Do not infer a curve between the glyphs.
        first_wind=min(i for label in winds for i in label['paths'])
        temp_numbers=[l for l in temp_numbers if max(l['paths'])<first_wind]
        if not temp_numbers:
            raise ValueError("No printed temperature stamps before the wind field")
        grouped=defaultdict(list)
        for label in temp_numbers:
            grouped[label['value']].append(label)
        levels=[]
        for value,labels in sorted(grouped.items()):
            strokes=[{'points':a.rounded(ps[i]['points']),'width_px':ps[i]['width_px']}for label in labels for i in label['paths']]
            levels.append({'temperature_c':value,'labels':[label['bounds']for label in labels],'lines':[],'label_strokes':strokes})
        symbols,_=source_symbols(ps,[box])
        symbols=[s for s in symbols if not any(a.inside(s['bounds'],b)for b in legends)]
        return {'schema_version':1,'status':'EXPERIMENTAL_UNVERIFIED','operationally_approved':False,
                'reference_axes_used':False,'printed_only':True,'product':'AUPA20','variant':v['id'],
                'source_sha256':v['source_sha256'],'image_sha256':pg['image_sha256'],'width':pg['width'],'height':pg['height'],
                'symbols':symbols,'panels':[{'pressure_hpa':200,'bounds':box,'levels':levels,'troughs':[],'ridges':[]}]}
    wind_start=max(i for l in temp_numbers for i in l['paths'])+1
    height_start=min(i for l in heights for i in l['paths'])-1
    pressure_start=max(i for i,p in enumerate(ps[:min(i for l in pressures for i in l['paths'])])if p['pdf_width']==3.14)+1
    pressure_end=next(i for i,p in enumerate(ps)if i>max(i for l in pressures for i in l['paths']) and len(p['points'])==5 and a.bounds(p['points'])in legends)
    masks=[[b[0]-20,box[1] if b[1]<pg['height']/2 else b[1]-20,b[2]+52,b[3]+35 if b[1]<pg['height']/2 else box[3]]for b in legends]
    wl,wd,wg=contours(ps,box,winds,1.57,wind_start,height_start,20,masks,save_review=save_review)
    pl,pd,pgroups=contours(ps,box,pressures,2.355,pressure_start,pressure_end,50,masks,save_review=save_review)
    masks=[[b[0]-20,box[1] if b[1]<pg['height']/2 else b[1]-20,b[2]+52,b[3]+35 if b[1]<pg['height']/2 else box[3]]for b in legends]
    for levels in [wl,pl]:
        for level in levels:
            lines=level['lines']
            def hole(p):return next((j for j,b in enumerate(masks)if a.inside([*p,*p],b,1)),None)
            changed=True
            while changed:
                changed=False
                for i,ln in enumerate(lines):
                    if ln['closed']:continue
                    if hole(ln['points'][0]) is not None and hole(ln['points'][0])==hole(ln['points'][-1]):
                        ln['closed']=True;changed=True;break
                    pairs=[(math.dist(ln['points'][e],other['points'][f]),j,e,f)for j,other in enumerate(lines)if j>i and not other['closed']for e in [0,-1]for f in [0,-1]if hole(ln['points'][e]) is not None and hole(ln['points'][e])==hole(other['points'][f])]
                    if pairs:
                        _,j,e,f=min(pairs);other=lines[j];ln['points']=(ln['points'][::-1]if e==0 else ln['points'])+(other['points'][::-1]if f==-1 else other['points']);ln['source_paths']+=other['source_paths'];ln['closed']=math.dist(ln['points'][0],ln['points'][-1])<13;lines.pop(j);changed=True;break
    for levels in [wl,pl]:
        for level in levels:
            for ln in level['lines']:
                if ln['closed']:continue
                for e in [0,-1]:
                    p=ln['points'][e];hole=next((m for m in masks if a.inside([*p,*p],m,1)),None)
                    if hole is not None:
                        target=[p[0],box[1]if hole[1]==box[1]else box[3]]
                        if e==0:ln['points'].insert(0,target)
                        else:ln['points'].append(target)
    base={'bounds':box,'forecast_hour':0}
    windbands=[high_rings({**base,'equivalent_levels':wl},k)for k in [40,60,80,100,120]]
    pressurebands=[high_rings({**base,'equivalent_levels':pl},l['value_k'])for l in pl]
    symbols,_=source_symbols(ps,[box]);symbols=[s for s in symbols if not any(a.inside(s['bounds'],b)for b in masks)]
    temps=[l for l in number(9.9,1.57)if -84<=l['value']<=-12 and l['value']%6==0]
    levels=[]
    for value in sorted({l['value']for l in temps}):
        group=[l for l in temps if l['value']==value];lines=[];points=[]
        for l in group:
            if points and math.dist(points[-1],l['point'])>110:
                if len(points)>1:lines.append({'points':a.rounded(points),'closed':False,'value_origin':'printed_stamp_sequence'})
                points=[]
            points.append(l['point'])
        if len(points)>1:lines.append({'points':a.rounded(points),'closed':False,'value_origin':'printed_stamp_sequence'})
        strokes=[{'points':a.rounded(p['points']),'width_px':p['width_px']}for l in group for p in ps if p['gray']==0 and a.inside(a.bounds(p['points']),l['bounds'],.2)]
        levels.append({'temperature_c':value,'lines':lines,'labels':[l['bounds']for l in group],'label_strokes':strokes})
    jet=[{'points':a.rounded(p['points']),'width_px':p['width_px'],'source_path':i}for i,p in enumerate(ps)if p['gray']==0 and p['pdf_width']==3.925 and a.inside(a.bounds(p['points']),box)]
    return {'schema_version':1,'status':'EXPERIMENTAL_UNVERIFIED','operationally_approved':False,'reference_axes_used':False,'product':'AUPA20','variant':v['id'],'source_sha256':v['source_sha256'],'image_sha256':pg['image_sha256'],'width':pg['width'],'height':pg['height'],'symbols':symbols,'panels':[{'pressure_hpa':200,'bounds':a.rounded([box[:2],box[2:]])[0]+a.rounded([box[:2],box[2:]])[1],'levels':levels,'troughs':[],'ridges':[],'excluded_boxes':masks,'native_jet_strokes':jet,'wind_bands':[{'threshold':k,'color':color,'rings':b['rings']}for k,color,b in zip([40,60,80,100,120],['#dcfce7','#a7edbc','#65d58d','#2aaf63','#087c3d'],windbands)],'wind_trace':{'unit':'kt','interval':20,'levels':[{'speed_kt':x['value_k'],'lines':x['lines']}for x in wl],'labels':[{'value':l['value'],'point':l['point']}for l in winds],**wd},'tropopause_levels':[{'pressure_hpa':x['value_k'],'lines':x['lines']}for x in pl],'tropopause_bands':[{'threshold':b['threshold_k'],'rings':b['rings'],'side_agreement':b['side_agreement']}for b in pressurebands],'tropopause_trace':{'unit':'hPa','interval':50,'label_interval':100,'source_contours':len(pgroups),'labels':[{'value':l['value'],'point':l['point']}for l in pressures],**pd}}]}
