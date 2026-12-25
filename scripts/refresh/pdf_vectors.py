"""Read the printed vector strokes in JMA source-image coordinates."""
import math
from statistics import median
from pypdf import PdfReader
from pypdf.generic import ContentStream


def read_vectors(source,width,height):
    page=PdfReader(source).pages[0]
    sx,sy=width/float(page.mediabox.width),height/float(page.mediabox.height)
    state=[1,0,0,1,0,0,1,0,0,[],0]
    stack=[]; paths=[]; points=[]; parts=[]
    def xy(x,y):
        a,b,c,d,e,f=state[:6]
        return [(a*x+c*y+e)*sx,(float(page.mediabox.height)-(b*x+d*y+f))*sy]
    for values,op in ContentStream(page.get_contents(),page.pdf).operations:
        if op==b'q':stack.append(state.copy())
        elif op==b'Q':state=stack.pop()
        elif op==b'cm':
            a,b,c,d,e,f=state[:6];aa,bb,cc,dd,ee,ff=map(float,values)
            state[:6]=[a*aa+c*bb,b*aa+d*bb,a*cc+c*dd,b*cc+d*dd,a*ee+c*ff+e,b*ee+d*ff+f]
        elif op==b'w':state[6]=float(values[0])
        elif op==b'G':state[7]=float(values[0])
        elif op==b'J':state[8]=int(values[0])
        elif op==b'd':state[9]=list(map(float,values[0]));state[10]=float(values[1])
        elif op==b'm':
            if points:parts.append(points)
            points=[xy(*map(float,values))]
        elif op==b'l':points.append(xy(*map(float,values)))
        elif op==b'c':
            p0=points[-1];p1=xy(*map(float,values[:2]));p2=xy(*map(float,values[2:4]));p3=xy(*map(float,values[4:6]))
            for t in [.125,.25,.375,.5,.625,.75,.875,1]:points.append([(1-t)**3*p0[i]+3*(1-t)**2*t*p1[i]+3*(1-t)*t*t*p2[i]+t**3*p3[i] for i in [0,1]])
        elif op==b're':
            if points:parts.append(points)
            x,y,w,h=map(float,values);points=[xy(x,y),xy(x+w,y),xy(x+w,y+h),xy(x,y+h),xy(x,y)]
        elif op==b'h':
            if points and points[-1]!=points[0]:points.append(points[0])
        elif op in [b'S',b's',b'f',b'f*',b'B',b'B*',b'n']:
            if points:parts.append(points)
            if op!=b'n':
                for p in parts:paths.append({'points':p,'pdf_width':state[6],'width_px':state[6]*math.hypot(state[0],state[1])*sx,'gray':state[7],'line_cap':['butt','round','square'][state[8]],'dash':state[9],'op':op.decode()})
            points=[];parts=[]
    assert not stack
    return paths


def bounds(points):return [min(p[0] for p in points),min(p[1] for p in points),max(p[0] for p in points),max(p[1] for p in points)]


def rounded(points):return [[round(x,2),round(y,2)] for x,y in points]


def hatch_rectangles(paths,box,min_length=2):
    """Use the PDF's repeated hatch drawing runs, excluding grid/text strokes.

    Meridian segments and glyph strokes can have the same thin vertical style.
    Hatch marks are emitted together across several regularly spaced columns.
    Keep short marks in the run while classifying it so they do not split a
    genuine hatch group; apply the display length threshold only afterwards.
    """
    groups=[];run=[]
    for p in paths:
        b=bounds(p['points'])
        eligible=(p['gray']==0 and p['pdf_width']==.785
                  and len(p['points'])==2
                  and abs(p['points'][0][0]-p['points'][1][0])<.02
                  and box[0]-.2<=b[0]<=b[2]<=box[2]+.2
                  and box[1]-.2<=b[1]<=b[3]<=box[3]+.2)
        if eligible:run.append(b)
        elif run:groups.append(run);run=[]
    if run:groups.append(run)
    result=[]
    for group in groups:
        xs=sorted(set(round(b[0],2) for b in group))
        gaps=[b-a for a,b in zip(xs,xs[1:]) if b-a>1]
        if len(gaps)<2:continue
        spacing=round(float(median(gaps)),2)
        if not 10<spacing<20:continue
        if any(abs(gap/spacing-round(gap/spacing))>.02 for gap in gaps):continue
        result.extend([[max(box[0],x-spacing/2),y,min(box[2],x+spacing/2),z]
                       for x,y,_,z in group if z-y>min_length])
    return result
