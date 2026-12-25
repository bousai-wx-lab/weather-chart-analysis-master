"""Read the source's native stamps and contours without inferring axes."""
import math
from collections import defaultdict
import numpy as np

from pdf_vectors import read_vectors, bounds, rounded, hatch_rectangles


DIGITS={
0:[[0,6],[0,1],[1,0],[3,0],[4,1],[4,6],[3,7],[1,7],[0,6]],
1:[[1,7],[1,0],[0,1]],
2:[[4,7],[0,7],[0,6],[4,3],[4,1],[3,0],[1,0],[0,1]],
3:[[0,6],[1,7],[3,7],[4,6],[4,4],[3,3],[4,2],[4,1],[3,0],[1,0],[0,1]],
4:[[4,5],[0,5],[3,0],[3,7]],
5:[[4,0],[0,0],[0,3],[3,3],[4,4],[4,6],[3,7],[1,7],[0,6]],
6:[[4,0],[0,4],[0,6],[1,7],[3,7],[4,6],[4,4],[3,3],[1,3]],
7:[[0,0],[4,0],[0,7]],
8:[[1,3],[0,4],[0,6],[1,7],[3,7],[4,6],[4,4],[3,3],[1,3],[0,2],[0,1],[1,0],[3,0],[4,1]],
9:[[0,7],[4,3],[4,1],[3,0],[1,0],[0,1],[0,3],[1,4],[3,4]]}


def glyphs(paths):
    out=[]
    for i,p in enumerate(paths):
        if p['gray']!=0: continue
        b=bounds(p['points']); h=b[3]-b[1]
        if h<5: continue
        q=(np.array(p['points'])-b[:2])*7/h
        for digit,shape in DIGITS.items():
            if q.shape==np.shape(shape) and np.max(np.abs(q-shape))<.06:
                out.append({'digit':digit,'bounds':b,'h':h,'stroke':i,'width':p['pdf_width']})
                break
    return out


def segment_distance(point,curve):
    q=np.asarray(curve); v=np.diff(q,axis=0); w=np.asarray(point)-q[:-1]
    t=np.clip(np.sum(w*v,axis=1)/np.maximum(np.sum(v*v,axis=1),1e-10),0,1)
    return float(np.min(np.linalg.norm(q[:-1]+t[:,None]*v-point,axis=1)))


def contains(curve,point):
    p=np.asarray(curve); x,y=point; hit=False
    for a,b in zip(p,np.vstack([p[1:],p[:1]])):
        if (a[1]>y)!=(b[1]>y) and x<(b[0]-a[0])*(y-a[1])/(b[1]-a[1])+a[0]: hit=not hit
    return hit


def join_fragments(raw,labels):
    groups=[{'paths':[i],'points':list(p['points']),'width':p['pdf_width'],'labels':[]} for i,p in raw]
    bridges=[]
    changed=True
    while changed:
        changed=False
        for i,a in enumerate(groups):
            for j in range(i+1,len(groups)):
                z=groups[j]
                if a['width']!=z['width']: continue
                hits=[(math.dist(a['points'][e],z['points'][f]),e,f) for e in (0,-1) for f in (0,-1)]
                distance,e,f=min(hits)
                if distance>.1: continue
                ap=a['points'][::-1] if e==0 else a['points']
                zp=z['points'][::-1] if f==-1 else z['points']
                groups[i]={'paths':a['paths']+z['paths'],'points':ap+zp[1:],'width':a['width'],'labels':a['labels']+z['labels']}
                groups.pop(j); changed=True; break
            if changed: break
    for label in labels:
        center=np.array(label['point']); b=label['bounds']; diag=math.hypot(b[2]-b[0],b[3]-b[1])
        closing=[]
        for i,g in enumerate(groups):
            if g['width']!=label['width'] or math.dist(g['points'][0],g['points'][-1])<.1: continue
            a=np.array(g['points'][0]); z=np.array(g['points'][-1])
            if max(np.linalg.norm(a-center),np.linalg.norm(z-center))<diag*.85 and np.dot(a-center,z-center)<0:
                closing.append((segment_distance(center,[a.tolist(),z.tolist()]),i))
        if closing:
            distance,i=min(closing)
            if distance<diag*.5:
                g=groups[i]; bridges.append({'label':label['height_m'],'points':[g['points'][-1],g['points'][0]],'distance':distance})
                g['points'].append(g['points'][0]); g['labels'].append(label)
                continue
        nearby=[]
        for i,g in enumerate(groups):
            if g['width']!=label['width']: continue
            for end in (0,-1):
                distance=np.linalg.norm(np.array(g['points'][end])-center)
                if distance<diag*.85: nearby.append((distance,i,end))
        pairs=[]
        for _,i,e in nearby:
            for _,j,f in nearby:
                if i>=j: continue
                a=np.array(groups[i]['points'][e]); z=np.array(groups[j]['points'][f])
                if np.dot(a-center,z-center)>0: continue
                gap=np.linalg.norm(a-z)
                if gap>diag*1.5: continue
                distance=segment_distance(center,[a.tolist(),z.tolist()])
                pairs.append((distance,i,e,j,f))
        if pairs:
            distance,i,e,j,f=min(pairs)
            if distance<min(18,diag*.3):
                a=groups[i]; z=groups[j]
                ap=a['points'][::-1] if e==0 else a['points']
                zp=z['points'][::-1] if f==-1 else z['points']
                bridges.append({'label':label['height_m'],'points':[ap[-1],zp[0]],'distance':distance})
                groups[i]={'paths':a['paths']+z['paths'],'points':ap+zp,'width':a['width'],'labels':a['labels']+z['labels']+[label]}
                groups.pop(j)
    groups.sort(key=lambda g:min(g['paths']))
    return groups,bridges

contour_contains = contains

COLD=['#a0d8fa','#74b9ef','#558ee0','#7460cb','#4c1d95']


def inside(b,box,tol=.2):return box[0]-tol<=b[0]<=b[2]<=box[2]+tol and box[1]-tol<=b[1]<=b[3]<=box[3]+tol


def frames(paths,w,h):
    return sorted([bounds(p['points']) for p in paths if len(p['points'])==5 and bounds(p['points'])[2]-bounds(p['points'])[0]>w*.6 and bounds(p['points'])[3]-bounds(p['points'])[1]>h*.25 and len(set(round(q[0],1) for q in p['points']))==2],key=lambda b:b[1])


def symbols(paths,boxes):
    templates={'L':[[0,0],[0,1],[1,1]],'W':[[0,0],[0,1],[.5,3/7],[1,1],[1,0]],'C':[[1,6/7],[.75,1],[.25,1],[0,6/7],[0,1/7],[.25,0],[.75,0],[1,1/7]],'D':[[0,0],[0,1],[.5,1],[1,6/7],[1,1/7],[.5,0],[0,0]]}
    out=[]; used=set()
    for i,p in enumerate(paths):
        if p['gray']!=0:continue
        b=bounds(p['points']);height=b[3]-b[1];width=b[2]-b[0]
        if not 18<height<37 or not any(inside(b,box) for box in boxes):continue
        letter=None;st=[p];ids=[i]
        if len(p['points'])<12 and width>0:
            q=np.array(p['points'])-b[:2];q/=np.array([width,height])
            for l,t in templates.items():
                if q.shape==np.shape(t) and np.max(abs(q-np.array(t)))<.005:letter=l;break
        if not letter and len(p['points'])==2 and i+2<len(paths):
            s=paths[i:i+3];bb=bounds([q for z in s for q in z['points']]);hh=bb[3]-bb[1]
            if all(z['gray']==0 and len(z['points'])==2 for z in s) and abs((bb[2]-bb[0])/hh-4/7)<.003:
                if sum(abs(z['points'][0][0]-z['points'][1][0])<.02 for z in s)==2 and sum(abs(z['points'][0][1]-z['points'][1][1])<.02 for z in s)==1:
                    letter='H';st=s;ids=[i,i+1,i+2];b=bb
        if letter and not any(j in used for j in ids):
            used.update(ids);out.append({'letter':letter,'bounds':rounded([b[:2],b[2:]])[0]+rounded([b[:2],b[2:]])[1],'strokes':[{'points':rounded(z['points']),'width_px':z['width_px']} for z in st]})
    return out,used


def numbers(paths,box,font,width):
    digits=[g for g in glyphs(paths) if abs(g['h']-font)<.6 and abs(g['width']-width)<.01 and inside(g['bounds'],box)]
    used=set();out=[]
    for d in sorted(digits,key=lambda z:z['stroke']):
        if d['stroke'] in used:continue
        run=[d]
        while True:
            a=run[-1];ns=[z for z in digits if z['stroke'] not in used and z not in run and abs(z['bounds'][1]-d['bounds'][1])<.2 and 3<(z['bounds'][0]-a['bounds'][0])*7/font<8]
            if not ns:break
            run.append(min(ns,key=lambda z:z['bounds'][0]))
        if len(run)>4:continue
        b=bounds([q for z in run for q in paths[z['stroke']]['points']]);value=int(''.join(str(z['digit']) for z in run));ids=[z['stroke'] for z in run]
        minus=[]
        for i in range(max(0,min(ids)-4),min(ids)):
            q=paths[i]['points'];bb=bounds(q)
            if paths[i]['gray']==0 and abs(paths[i]['pdf_width']-width)<.01 and len(q)==2 and abs(q[0][1]-q[1][1])<.1 and abs((bb[2]-bb[0])*7/font-4)<.08 and abs(bb[1]-(b[1]+font*4/7))<font*.2 and 0<b[0]-bb[2]<font*.5:minus=[i];b[0]=bb[0]
        if minus:value=-value
        ids=minus+ids;used.update(ids)
        out.append({'value':value,'bounds':b,'point':[(b[0]+b[2])/2,(b[1]+b[3])/2],'width':width,'paths':ids})
    return out


def temperature(paths,box,font,style,step,excluded,wind=False,interleaved=False,forecast=False,warm_points=()):
    if interleaved and not wind:
        return dashed_temperature(paths,box,font,style,step,excluded)
    labelbox=[box[0]-font,box[1]-font,box[2]+font,box[3]+font] if forecast else box
    labels=[l for l in numbers(paths,labelbox,font,style) if (40<=l['value']<=120 if wind else -70<=l['value']<=48) and l['value']%step==0]
    allglyphs=glyphs(paths);numeric_ids={g['stroke'] for g in allglyphs}
    native_dash=any(p['dash'] and p['pdf_width']==style and inside(bounds(p['points']),box) for p in paths)
    glyphids={i for l in labels for i in l['paths']}
    # Auxiliary font strokes are confined to the glyph's bounding rectangle.
    def istext(i,p):return i in glyphids or any(inside(bounds(p['points']),l['bounds'],1) for l in labels)
    groups=[];q=[];ids=[];native=[]
    def finish():
        nonlocal q,ids
        if len(q)>4 and sum(math.dist(a,b) for a,b in zip(q,q[1:]))>75:groups.append({'points':q,'paths':ids,'width':style,'labels':[]})
        q=[];ids=[]
    for i,p in enumerate(paths):
        if p['gray']!=0 or abs(p['pdf_width']-style)>.01 or not inside(bounds(p['points']),box):continue
        if i in excluded or i in numeric_ids or istext(i,p):continue
        if not interleaved and i>=min((j for l in labels for j in l['paths']),default=len(paths)):continue
        if native_dash and not p['dash']:continue
        if style==1.57 and not p['dash'] and sum(math.dist(a,b) for a,b in zip(p['points'],p['points'][1:]))>40:continue
        b=bounds(p['points'])
        # Station wind barbs are isolated; contour strokes form a long sequence.
        if len(p['points'])<2:continue
        if forecast:
            native.append((i,p))
            continue
        if q:
            gap=math.dist(q[-1],p['points'][0]);near=any(math.dist(q[-1],l['point'])+math.dist(p['points'][0],l['point'])<gap+(font*1.5 if forecast else 25) for l in labels)
            if gap>25 and not (near and gap<font*5):finish()
            elif len(q)>8 and math.dist(q[0],q[-1])<3 and gap>5:finish()
        q+=p['points'];ids.append(i)
    finish()
    if forecast:
        labels=[{**l,'height_m':l['value']} for l in labels]
        groups,_=join_fragments(native,labels)
        # Temperature labels can be placed beside a nearly vertical contour,
        # rather than centred on its gap. Join only consecutive native paths
        # whose two interior endpoints lie beside that same printed label.
        for label in labels:
            if any(label in g['labels'] for g in groups):continue
            center=label['point'];candidates=[]
            for i,g in enumerate(groups):
                if math.dist(g['points'][0],g['points'][-1])<.1:continue
                for end in (0,-1):
                    d=math.dist(g['points'][end],center)
                    if d<font*2.2:candidates.append((d,i,end))
            pairs=[]
            for da,i,e in candidates:
                for db,j,f in candidates:
                    if i>j or (i==j and e>=f):continue
                    a,b=groups[i]['points'][e],groups[j]['points'][f]
                    if i!=j and abs(max(groups[i]['paths'])-min(groups[j]['paths']))!=1:continue
                    if math.dist(a,b)<font*3 and segment_distance(center,[a,b])<font*1.2:pairs.append((da+db,i,e,j,f))
            if not pairs:continue
            _,i,e,j,f=min(pairs)
            if i==j:
                groups[i]['points'].append(groups[i]['points'][0]);groups[i]['labels'].append(label)
            else:
                a,z=groups[i],groups[j];ap=a['points'][::-1] if e==0 else a['points'];zp=z['points'][::-1] if f==-1 else z['points']
                groups[i]={'paths':a['paths']+z['paths'],'points':ap+zp,'width':style,'labels':a['labels']+z['labels']+[label]};groups.pop(j)
        edge=lambda p:min(abs(p[0]-box[0]),abs(p[0]-box[2]),abs(p[1]-box[1]),abs(p[1]-box[3]))<12
        # Station graphics and unresolved fragments cannot bound a temperature
        # region. Keep native loops and contours that reach the map frame.
        groups=[g for g in groups if math.dist(g['points'][0],g['points'][-1])<12 or (edge(g['points'][0]) and edge(g['points'][-1]))]
    pinned={}; diagnostics=[]
    for l in labels:
        if not groups:break
        def label_distance(g):
            if forecast:
                # Numeric stamps interrupt their own contour. A neighbouring
                # contour may be closer than that intentional gap.
                for aa,bb in zip(g['paths'],g['paths'][1:]):
                    a=paths[aa]['points'][-1]; b=paths[bb]['points'][0]
                    if math.dist(a,l['point'])+math.dist(b,l['point'])<math.dist(a,b)+font*.9:
                        return segment_distance(l['point'],[a,b])*.1
                d=segment_distance(l['point'],g['points'])
                return d if d<font*.4 else d+font*2
            return segment_distance(l['point'],g['points'])
        joined=[i for i,g in enumerate(groups) if l in g['labels']]
        d,i=(0,joined[0]) if joined else min((label_distance(g),i) for i,g in enumerate(groups))
        if d<max(26,font*1.4):
            if i in pinned and pinned[i]!=l['value']:diagnostics.append({'status':'conflicting_labels','values':[pinned[i],l['value']]});pinned.pop(i,None);continue
            pinned[i]=l['value']
            if l not in groups[i]['labels']:groups[i]['labels'].append(l)
    order=sorted(pinned)
    if any(pinned[j]<pinned[i] for i,j in zip(order,order[1:])):
        diagnostics.append({'status':'nonascending_drawing_order'});order=[]
    assigned=dict(pinned)
    # Only interpolate the discrete contour order between adjacent printed levels.
    # No extrapolation beyond the first/last readable label.
    for a,b in zip(order,order[1:]):
        va,vb=pinned[a],pinned[b];n=(vb-va)//step
        if n==1 and b-a==1:continue
        if n==0:
            for i in range(a+1,b):assigned[i]=va
        elif b-a==n:
            for i in range(a+1,b):assigned[i]=va+(i-a)*step
    if len(pinned)>2 and len(set(pinned.values()))>=3:
        first,last=(0,len(groups)-1) if forecast else (min(pinned),max(pinned))
        family=groups[first:last+1]
        anchors=[{'height_m':label['value'],'bounds':label['bounds'],'point':label['point'],'width':style,'contour_group':i-first} for i in range(first,last+1) for label in groups[i]['labels']]
        try:
            curves,diag=infer_temperature_order(family,anchors,step,box,warm_points) if forecast else infer_order(family,anchors,step)
            for i,c in enumerate(curves,first):assigned[i]=c['actual_height_m']
            diagnostics.append({'status':'experimental_discrete_contour_order','assigned_groups':len(curves),'fit_cost':diag['order_fit_cost']})
        except ValueError as e:diagnostics.append({'status':'discrete_contour_order_not_resolved','error':str(e)})
    levels=defaultdict(lambda:{'lines':[],'labels':[],'label_strokes':[]})
    for i,value in assigned.items():
        g=groups[i];pts=g['points'];closed=math.dist(pts[0],pts[-1])<12
        levels[value]['lines'].append({'points':rounded(pts),'closed':closed,'value_origin':'printed_label' if i in pinned else 'adjacent_contour_order','source_paths':g['paths']})
        levels[value]['labels']+= [l['bounds'] for l in g['labels']]
        for label in g['labels']:
            for p in paths:
                if p['gray']==0 and inside(bounds(p['points']),label['bounds'],.2):levels[value]['label_strokes'].append({'points':rounded(p['points']),'width_px':p['width_px']})
    return [{'temperature_c':v,**z} for v,z in sorted(levels.items())],{'labels':len(labels),'contour_groups':len(groups),'assigned_groups':len(assigned),'unassigned_groups':len(groups)-len(assigned),'diagnostics':diagnostics}


def dashed_temperature(paths,box,font,style,step,excluded,stamp_tolerance=1.2,stamp_gap_limit=3.5):
    """Read FEAS physical dash strokes without concatenating nearby contours.

    Only a regular dash gap or a gap interrupted by that contour's numeric
    stamp can join strokes. Tiny closed contours remain independent. Numeric
    values are assigned after connectivity, never used to invent a route.
    """
    labels=[l for l in numbers(paths,box,font,style)
            if -70<=l['value']<=48 and l['value']%step==0]
    numeric={g['stroke'] for g in glyphs(paths)}
    lengths={i:sum(math.dist(a,b) for a,b in zip(p['points'],p['points'][1:]))
             for i,p in enumerate(paths) if p['gray']==0 and abs(p['pdf_width']-style)<.01
             and len(p['points'])>=2 and inside(bounds(p['points']),box)}
    histogram=defaultdict(int)
    for size in lengths.values():
        if size<font:histogram[round(size,1)]+=1
    dash=max(histogram,key=histogram.get)
    if histogram[dash]<100:raise ValueError('Regular source dash family not found')
    raw=[]
    for i,size in lengths.items():
        p=paths[i]
        if i in excluded or i in numeric or size>dash*1.04:continue
        raw.append((i,p))
    groups=[];q=[];ids=[];stamps=[];bridges=[]
    def finish():
        nonlocal q,ids,stamps,bridges
        if len(ids)>=3:
            groups.append({'points':q,'paths':ids,'labels':stamps,'width':style,'bridges':bridges})
        q=[];ids=[];stamps=[];bridges=[]
    for i,p in raw:
        points=p['points']
        if q:
            gap=math.dist(q[-1],points[0]);label=None
            if gap>dash*1.12:
                # The numeric glyphs must occur between these two dash paths.
                # A remote stamp beside an arbitrary long gap is insufficient.
                candidates=[l for l in labels if ids[-1]<min(l['paths']) and max(l['paths'])<i
                            and max(math.dist(q[-1],l['point']),math.dist(points[0],l['point']))<font*2.5
                            and segment_distance(l['point'],[q[-1],points[0]])<font*stamp_tolerance
                            and gap<font*stamp_gap_limit]
                if candidates:label=min(candidates,key=lambda l:segment_distance(l['point'],[q[-1],points[0]]))
                else:finish()
            if q and label:
                stamps.append(label);bridges.append({'kind':'numeric_stamp','points':[q[-1],points[0]],'value':label['value']})
        q+=points;ids.append(i)
    finish()
    # Match stamps embedded in native drawing order, including labels at one
    # end of a small closed curve. Do not snap to a neighbouring isotherm.
    for l in labels:
        candidates=[(segment_distance(l['point'],g['points']),j) for j,g in enumerate(groups)
                    if min(g['paths'])<=min(l['paths'])<=max(g['paths'])
                    or (abs(min(l['paths'])-max(g['paths']))<5)]
        if candidates:
            distance,j=min(candidates)
            if distance<font*2 and l not in groups[j]['labels']:groups[j]['labels'].append(l)
    anchors=[]
    for j,g in enumerate(groups):
        values={l['value'] for l in g['labels']}
        if len(values)>1:raise ValueError('A dashed contour has conflicting numeric stamps')
        for l in g['labels']:anchors.append({**l,'height_m':l['value'],'contour_group':j})
    source_symbols,_=symbols(paths,[box])
    points_for=lambda letter:[[(s['bounds'][0]+s['bounds'][2])/2,(s['bounds'][1]+s['bounds'][3])/2]
                              for s in source_symbols if s['letter']==letter]
    curves,diag=infer_temperature_order(groups,anchors,step,box,points_for('W'),points_for('C'))
    levels=defaultdict(lambda:{'lines':[],'labels':[],'label_strokes':[]})
    for g,c in zip(groups,curves):
        value=c['actual_height_m'];closed=math.dist(g['points'][0],g['points'][-1])<=dash*1.12
        levels[value]['lines'].append({'points':rounded(g['points']),'closed':closed,
            'value_origin':'printed_label' if g['labels'] else 'adjacent_contour_order',
            'source_paths':g['paths'],'source_bridges':g['bridges']})
        levels[value]['labels'] += [l['bounds'] for l in g['labels']]
    return [{'temperature_c':v,**z} for v,z in sorted(levels.items())],{
        'labels':len(labels),'contour_groups':len(groups),'assigned_groups':len(groups),
        'unassigned_groups':0,'native_dash_length_px':dash,'diagnostics':[diag]}


def stamps300(paths,box):
    labels=[l for l in numbers(paths,box,10.1,1.57) if -81<=l['value']<=-15 and l['value']%6==3]
    levels=[]
    for value in sorted(set(l['value'] for l in labels)):
        group=[l for l in labels if l['value']==value];lines=[];pts=[]
        for l in group:
            if pts and math.dist(pts[-1],l['point'])>110:
                if len(pts)>1:lines.append({'points':rounded(pts),'closed':False,'value_origin':'printed_stamp_sequence'})
                pts=[]
            pts.append(l['point'])
        if len(pts)>1:lines.append({'points':rounded(pts),'closed':False,'value_origin':'printed_stamp_sequence'})
        strokes=[{'points':rounded(p['points']),'width_px':p['width_px']} for l in group for p in paths if p['gray']==0 and inside(bounds(p['points']),l['bounds'],.2)]
        levels.append({'temperature_c':value,'lines':lines,'labels':[l['bounds'] for l in group],'label_strokes':strokes})
    return levels


def infer_temperature_order(groups,labels,interval,box,warm_points,cold_points=()):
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


def infer_order(groups,labels,interval):
    pinned={}
    for l in labels:
        eligible=[(segment_distance(l['point'],g['points']),i) for i,g in enumerate(groups) if abs(g['width']-l['width'])<.01]
        if not eligible:continue
        d,i=min(eligible)
        if d>40:continue
        if i in pinned and pinned[i]!=l['height_m']:raise ValueError('Conflicting source height labels')
        pinned[i]=l['height_m']
    if len(set(pinned.values()))<3:raise ValueError('Too few readable height levels')
    if any(b<a for a,b in zip([v for i,v in sorted(pinned.items())],[v for i,v in sorted(pinned.items())][1:])):raise ValueError('Height contour order is not consistently ascending')
    samples=np.array([p for i in pinned for p in groups[i]['points'][::8]]);hs=np.array([pinned[i] for i in pinned for p in groups[i]['points'][::8]])
    estimates=[]
    for g in groups:
        q=np.array(g['points'])[::8];d=np.linalg.norm(q[:,None]-samples[None],axis=2);near=np.argsort(d,axis=1)[:,:8];dd=np.take_along_axis(d,near,axis=1);weights=1/np.maximum(dd,2)**2
        estimates.append(float(np.median(np.sum(hs[near]*weights,axis=1)/np.sum(weights,axis=1))))
    domain=range(min(pinned.values())-3*interval,max(pinned.values())+3*interval+1,interval);states={}
    for i,g in enumerate(groups):
        new={}
        for h in domain:
            if i in pinned and pinned[i]!=h:continue
            if interval==60 and ((g['width']>3)==(h%300!=0)):continue
            cost=((h-estimates[i])/(interval*1.5))**2
            if not i:new[h]=(cost,[h]);continue
            for old,(score,path) in states.items():
                if h-old in (0,interval) and (h not in new or score+cost<new[h][0]):new[h]=(score+cost,path+[h])
        states=new
        if not states:raise ValueError('No source-consistent contour order')
    score,assigned=min(states.values());contours=[]
    for i,(g,h) in enumerate(zip(groups,assigned)):
        contours.append({'id':f'contour-{i}','height_m':h*60/interval,'actual_height_m':h,'points':g['points'],'closed':math.dist(g['points'][0],g['points'][-1])<2,'source_paths':g['paths'],'height_origin':'printed_label' if i in pinned else 'experimental_order_inference','label_gaps':[l['bounds'] for l in g['labels']]})
    return contours,{'label_matches':len(pinned),'inferred_height_count':len(groups)-len(pinned),'order_fit_cost':score,'interval_m':interval,'assignment_status':'EXPERIMENTAL_UNVERIFIED'}


def cold_rings(panel):
    b=panel['bounds'];l,t,r,z=b;perimeter=2*(r-l+z-t)
    def boundary(p):
        x,y=p;items=[(abs(y-t),x-l),(abs(x-r),r-l+y-t),(abs(y-z),r-l+z-t+r-x),(abs(x-l),2*(r-l)+z-t+z-y)]
        d,s=min(items);return s if d<12 else None
    def corner(s):
        s%=perimeter
        if s<=r-l:return [l+s,t]
        s-=r-l
        if s<=z-t:return [r,t+s]
        s-=z-t
        if s<=r-l:return [r-s,z]
        return [l,z-(s-(r-l))]
    def includes(poly,p):
        x,y=p;hit=False
        for a,c in zip(poly,poly[1:]+poly[:1]):
            if (a[1]>y)!=(c[1]>y) and x<(c[0]-a[0])*(y-a[1])/(c[1]-a[1])+a[0]:hit=not hit
        return hit
    refs=[(lev['temperature_c'],line['points'][len(line['points'])//2]) for lev in panel['levels'] for line in lev['lines']]
    result=[]
    for threshold in panel.get('cold_thresholds',[]):
        lev=next((q for q in panel['levels'] if q['temperature_c']==threshold),None)
        if not lev:continue
        rings=[]
        for line in lev['lines']:
            pts=line['points'];polys=[]
            if line['closed']:polys=[pts]
            else:
                a=boundary(pts[0]);c=boundary(pts[-1])
                if a is None or c is None:continue
                corners=[0,r-l,r-l+z-t,2*(r-l)+z-t,perimeter]
                for start,end,q in [(c,a,pts),(a,c,list(reversed(pts)))]:
                    if end<=start:end+=perimeter
                    between=sorted(v+k*perimeter for v in corners[:-1] for k in [0,1] if start<v+k*perimeter<end)
                    polys.append(q+[corner(v) for v in between]+[corner(end)])
            scores=[]
            for poly in polys:
                cold=sum(includes(poly,p) for v,p in refs if v<threshold);warm=sum(includes(poly,p) for v,p in refs if v>threshold)
                scores.append((cold-warm,cold,poly))
            if scores:
                score,cold,poly=max(scores,key=lambda x:x[0])
                if (score>0 and cold>0) or (len(scores)==2 and score>=0 and min(s[0] for s in scores)<score):rings.append(poly)
        if rings:result.append({'threshold':threshold,'color':COLD[panel['cold_thresholds'].index(threshold)],'rings':rings})
    return result


def hatch(paths,box):
    return hatch_rectangles(paths,box)


def wet(paths,box):
    dots=[]
    for p in paths:
        b=bounds(p['points'])
        if p['gray']==0 and len(p['points'])==5 and 1<b[2]-b[0]<1.4 and 1<b[3]-b[1]<1.4 and inside(b,box):dots.append([(b[0]+b[2])/2,(b[1]+b[3])/2])
    xs=sorted(set(round(p[0],2) for p in dots));gaps=[b-a for a,b in zip(xs,xs[1:]) if b-a>1]
    spacing=float(np.median(gaps)) if gaps else 14.03
    if not 12<spacing<16:return []
    return [[max(box[0],x-spacing/2),max(box[1],y-spacing/2),min(box[2],x+spacing/2),min(box[3],y+spacing/2)] for x,y in dots]
