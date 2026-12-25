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

import aupa20 as upper
from native import contains


PRESSURES={'FUPA252':250,'FUPA302':300,'FUPA402':400,'FUPA502':500}


def decode(product,v,*,source=None,image=None,save_review=True,temperature_only=False):
    pg=v['pages'][0];code=product['code'];pressure=PRESSURES[code]
    src=source
    assert hashlib.sha256(src.read_bytes()).hexdigest()==v['source_sha256']
    assert hashlib.sha256((image or REPO/pg['image_path']).read_bytes()).hexdigest()==pg['image_sha256']
    ps=a.read_vectors(src,pg['width'],pg['height']);frames=a.frames(ps,pg['width'],pg['height']);assert len(frames)==1;box=frames[0]
    legends=[a.bounds(p['points'])for p in ps if len(p['points'])==5 and 250<a.bounds(p['points'])[2]-a.bounds(p['points'])[0]<300 and 100<a.bounds(p['points'])[3]-a.bounds(p['points'])[1]<140]
    assert len(legends)==2
    masks=[[b[0]-60,box[1]if b[1]<pg['height']/2 else b[1]-60,b[2]+85,b[3]+35 if b[1]<pg['height']/2 else box[3]]for b in legends]
    glyphs=[g for g in a.glyphs(ps)if g['width']==1.57 and a.inside(g['bounds'],box) and not any(a.inside(g['bounds'],b)for b in legends)]
    font=Counter(round(g['h'],2)for g in glyphs if 17<g['h']<26).most_common(1)[0][0]
    tempfont=Counter(round(g['h'],2)for g in glyphs if 6<g['h']<12).most_common(1)[0][0]
    winds=[l for l in a.numbers(ps,box,font,1.57)if 20<=l['value']<=160 and l['value']%20==0 and not any(a.inside(l['bounds'],b)for b in legends)]
    temps=[l for l in a.numbers(ps,box,tempfont,1.57)if -84<=l['value']<=6 and l['value']%6==0]
    assert winds and temps
    groups=[];diag={'order_fit_cost':0}
    decode_wind=pressure!=500 and not temperature_only
    if decode_wind:
        # Forecasts draw the entire native isotach set before its numeric stamps.
        # No station-report strokes or temperature glyphs are accepted as dashes.
        cutoff=min(i for l in winds for i in l['paths'])
        raw=[]
        for i,p in enumerate(ps[:cutoff]):
            if p['pdf_width']!=1.57 or p['gray']!=0 or not a.inside(a.bounds(p['points']),box):continue
            length=sum(math.dist(x,y)for x,y in zip(p['points'],p['points'][1:]));raw.append((i,p,length))
        dash=Counter(round(z,1)for _,_,z in raw if z<20).most_common(1)[0][0]
        groups=[];pts=[];ids=[];stamps=[]
        def finish():
            nonlocal pts,ids,stamps
            if len(ids)>=3:
                gap=[pts[-1],pts[0]]
                def forward(q,r):
                    u=[r[j]-q[j]for j in range(2)];v=[gap[1][j]-gap[0][j]for j in range(2)]
                    return sum(x*y for x,y in zip(u,v))/(math.hypot(*u)*math.hypot(*v)or 1)>.4
                choices=[l for l in winds if max(math.dist(q,l['point'])for q in gap)<font*3.5 and a.segment_distance(l['point'],gap)<font*.65 and math.dist(*gap)<font*(4 if l["value"]<100 else 5) and forward(pts[-2],pts[-1]) and forward(pts[0],pts[1])]
                if math.dist(*gap)>dash*1.2 and choices:
                    stamps.append(min(choices,key=lambda l:a.segment_distance(l['point'],gap)));pts.append(pts[0])
                groups.append({'points':pts,'paths':ids,'labels':stamps,'width':1.57})
            pts=[];ids=[];stamps=[]
        for i,p,length in raw:
            if length>dash*1.1:continue
            if len(ids)>=3 and math.dist(pts[0],pts[-1])<.5:finish()
            if pts and math.dist(pts[-1],p['points'][0])>dash*1.2:
                gap=[pts[-1],p['points'][0]]
                choices=[l for l in winds if max(math.dist(q,l['point'])for q in gap)<font*3.5 and a.segment_distance(l['point'],gap)<font*1.5 and math.dist(*gap)<font*(4 if l["value"]<100 else 5)]
                if choices:stamps.append(min(choices,key=lambda l:a.segment_distance(l['point'],gap)))
                elif not(math.dist(*gap)<font*4.5 and any(all(a.inside([*q,*q],m,1)for q in gap)for m in masks)):finish()
            pts+=p['points'];ids.append(i)
        finish();assert groups
        anchors=[]
        for j,g in enumerate(groups):
            assert len({l['value']for l in g['labels']})<=1,('source isotach conflict',j)
            anchors.extend({**label,'height_m':label['value'],'contour_group':j}for label in g['labels'])
        assert {l['value']for l in anchors}=={l['value']for l in winds}
        # All four forecast fields start with the unlabelled 20kt source run.
        # The 40kt stamps bind the next run. Preserve this lower interval so it
        # cannot be merged into 40kt and incorrectly color the weak southern wind.
        first_labelled=min(l['contour_group']for l in anchors)
        assert first_labelled>0 and min(l['height_m']for l in anchors)==40
        weak_run=max(range(first_labelled),key=lambda j:sum(math.dist(x,y)for x,y in zip(groups[j]['points'],groups[j]['points'][1:])))
        anchors.extend({'contour_group':j,'height_m':20}for j in [0,weak_run])
        curves,diag=upper.infer_aupa_order(groups,anchors,20,box,(),masks=masks,minimum_pins=2)
        if diag['order_fit_cost']>2 and save_review:
            (HERE/'wind-review.json').write_text(json.dumps({'variant':v['id'],'box':box,'masks':masks,'groups':groups,'labels':winds,'curves':curves,'diag':diag}))
        assert diag['order_fit_cost']<=2,diag
        windlevels=defaultdict(list)
        for g,c in zip(groups,curves):windlevels[c['actual_height_m']].append({'points':a.rounded(g['points']),'closed':math.dist(g['points'][0],g['points'][-1])<dash*1.2,'source_paths':g['paths']})
        wl=[{'value_k':v,'lines':ls}for v,ls in sorted(windlevels.items())]
        if save_review:
            (HERE/'wind-review.json').write_text(json.dumps({'variant':v['id'],'box':box,'masks':masks,'groups':groups,'labels':winds,'curves':curves,'diag':diag}))
        for level in wl:
            for ln in level['lines']:
                if ln['closed']:continue
                hole=lambda pt:next((m for m in masks if a.inside([*pt,*pt],m,1)),None)
                first,last=hole(ln['points'][0]),hole(ln['points'][-1])
                if first is not None and first==last:ln['closed']=True;continue
                for edge in [0,-1]:
                    pt=ln['points'][edge];mask=hole(pt)
                    if mask is not None:
                        boundary=[pt[0],box[1]if mask[1]==box[1]else box[3]]
                        if edge==0:ln['points'].insert(0,boundary)
                        else:ln['points'].append(boundary)
    reviewed_upper=[]
    if decode_wind:
        lines=wl[-1]['lines']
        for i,line in enumerate(lines):
            if line['closed'] and any(j!=i and outer['closed'] and all(contains(outer['points'],p) for p in line['points'][::5]) for j,outer in enumerate(lines)):
                raise ValueError("Unreviewed nested upper wind contours")
    levels=[]
    for value in sorted({l['value']for l in temps}):
        group=[l for l in temps if l['value']==value];lines=[];points=[]
        for l in group:
            if points and math.dist(points[-1],l['point'])>110:
                if len(points)>1:lines.append({'points':a.rounded(points),'closed':False,'value_origin':'printed_stamp_sequence'})
                points=[]
            points.append(l['point'])
        if len(points)>1:lines.append({'points':a.rounded(points),'closed':False,'value_origin':'printed_stamp_sequence'})
        strokes=[{'points':a.rounded(ps[i]['points']),'width_px':ps[i]['width_px']}for l in group for i in l['paths']]
        levels.append({'temperature_c':value,'lines':lines,'labels':[l['bounds']for l in group],'label_strokes':strokes})
    symbols,excluded=upper.source_symbols(ps,[box]);symbols=[s for s in symbols if not any(a.inside(s['bounds'],b)for b in masks)]
    panel={'pressure_hpa':pressure,'forecast_hour':24,'bounds':[round(v,2)for v in box],'levels':levels,'troughs':[],'ridges':[],'excluded_boxes':masks,'jet_guides':[]}
    if decode_wind:
        bands=[upper.high_rings({'bounds':box,'forecast_hour':24,'equivalent_levels':wl},k)if any(l['value_k']==k for l in wl)else{'rings':[]}for k in [40,60,80,100,120]]
        panel.update(wind_bands=[{'threshold':k,'color':color,'rings':b['rings']}for k,color,b in zip([40,60,80,100,120],['#dcfce7','#a7edbc','#65d58d','#2aaf63','#087c3d'],bands)],wind_trace={'unit':'kt','interval':20,'label_interval':40,'minimum_source_contour_kt':20,'source_contours':len(groups),'levels':[{'speed_kt':x['value_k'],'lines':x['lines']}for x in wl],'labels':[{'value':l['value'],'point':l['point']}for l in winds],'order_fit_cost':diag['order_fit_cost'],'reviewed_upper_isotachs':reviewed_upper})
    data={'schema_version':1,'status':'EXPERIMENTAL_UNVERIFIED','operationally_approved':False,'reference_axes_used':False,'product':code,'variant':v['id'],'source_sha256':v['source_sha256'],'image_sha256':pg['image_sha256'],'width':pg['width'],'height':pg['height'],'symbols':symbols,'panels':[panel]}
    if not decode_wind:
        data['printed_only']=True
    return data
