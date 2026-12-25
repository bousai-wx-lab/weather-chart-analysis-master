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


def decode(v,code='AUPA25',pressure=250,*,source=None,image=None,save_review=True,temperature_only=False):
    pg=v['pages'][0]
    assert code in ['AUPA25','AUPN30'] and v['id'].startswith(code.lower()+'-')
    src=source
    assert hashlib.sha256(src.read_bytes()).hexdigest()==v['source_sha256']
    assert hashlib.sha256((image or REPO/pg['image_path']).read_bytes()).hexdigest()==pg['image_sha256']
    ps=a.read_vectors(src,pg['width'],pg['height']);box=a.frames(ps,pg['width'],pg['height'])[0]
    legends=[a.bounds(p['points'])for p in ps if len(p['points'])==5 and 250<a.bounds(p['points'])[2]-a.bounds(p['points'])[0]<300 and 100<a.bounds(p['points'])[3]-a.bounds(p['points'])[1]<140]
    assert len(legends)==2
    number=lambda font,width:[l for l in a.numbers(ps,box,font,width)if not any(a.inside(l['bounds'],b)for b in legends)]
    winds=[l for l in number(24.75,1.57)if 20<=l['value']<=160 and l['value']%20==0]
    heights=[l for l in number(24.75,3.14)if l['value']>500]
    # Spot-temperature sequences precede isotachs. Later station reports are
    # individual observations, not grid-isotherm stamps, even at the same font.
    first_wind=min(i for l in winds for i in l['paths'])
    temps=[l for l in number(9.9,1.57)if -84<=l['value']<=-12 and l['value']%6==0 and max(l['paths'])<first_wind]
    legend_right_margin=70 if code=='AUPN30' else 52
    masks=[[b[0]-20,box[1] if b[1]<pg['height']/2 else b[1]-20,b[2]+legend_right_margin,b[3]+35 if b[1]<pg['height']/2 else box[3]]for b in legends]
    if temperature_only:
        if not temps:
            raise ValueError("No printed temperature stamps before the wind field")
        grouped = defaultdict(list)
        for label in temps:
            grouped[label["value"]].append(label)
        levels = []
        for value, labels in sorted(grouped.items()):
            strokes = [{"points": a.rounded(ps[i]["points"]), "width_px": ps[i]["width_px"]}
                       for label in labels for i in label["paths"]]
            levels.append({"temperature_c": value, "labels": [label["bounds"] for label in labels],
                           "lines": [], "label_strokes": strokes})
        symbols, _ = upper.source_symbols(ps, [box])
        symbols = [s for s in symbols if not any(a.inside(s["bounds"], b) for b in masks)]
        return {"schema_version": 1, "status": "EXPERIMENTAL_UNVERIFIED", "operationally_approved": False,
                "reference_axes_used": False, "printed_only": True, "product": code, "variant": v["id"],
                "source_sha256": v["source_sha256"], "image_sha256": pg["image_sha256"], "width": pg["width"],
                "height": pg["height"], "symbols": symbols, "panels": [{"pressure_hpa": pressure, "bounds": box,
                    "levels": levels, "troughs": [], "ridges": [], "excluded_boxes": masks}]}
    wl,wd,wg=upper.contours(ps,box,winds,1.57,max(i for l in temps for i in l['paths'])+1,min(i for l in heights for i in l['paths'])-1,20,masks,label_offset_ratio=1.75 if code=='AUPN30' else 1.5,save_review=save_review)
    assert wd['order_fit_cost']<=2
    for level in wl:
        lines=level['lines']
        hole=lambda p:next((j for j,b in enumerate(masks)if a.inside([*p,*p],b,1)),None)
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
        for ln in lines:
            if ln['closed']:continue
            for e in [0,-1]:
                pt=ln['points'][e];h=next((m for m in masks if a.inside([*pt,*pt],m,1)),None)
                if h is not None:
                    target=[pt[0],box[1]if h[1]==box[1]else box[3]]
                    if e==0:ln['points'].insert(0,target)
                    else:ln['points'].append(target)
    bands=[upper.high_rings({'bounds':box,'forecast_hour':0,'equivalent_levels':wl},k)for k in [40,60,80,100,120]]
    symbols,_=upper.source_symbols(ps,[box]);symbols=[s for s in symbols if not any(a.inside(s['bounds'],b)for b in masks)]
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
    return {'schema_version':1,'status':'EXPERIMENTAL_UNVERIFIED','operationally_approved':False,'reference_axes_used':False,'product':code,'variant':v['id'],'source_sha256':v['source_sha256'],'image_sha256':pg['image_sha256'],'width':pg['width'],'height':pg['height'],'symbols':symbols,'panels':[{'pressure_hpa':pressure,'bounds':a.rounded([box[:2],box[2:]])[0]+a.rounded([box[:2],box[2:]])[1],'levels':levels,'troughs':[],'ridges':[],'excluded_boxes':masks,'jet_guides':[],'wind_bands':[{'threshold':k,'color':color,'rings':b['rings']}for k,color,b in zip([40,60,80,100,120],['#dcfce7','#a7edbc','#65d58d','#2aaf63','#087c3d'],bands)],'wind_trace':{'unit':'kt','interval':20,'source_contours':len(wg),'levels':[{'speed_kt':x['value_k'],'lines':x['lines']}for x in wl],'labels':[{'value':l['value'],'point':l['point']}for l in winds],**wd}}]}
