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


HOURS=dict(zip(['FEAS502','FEAS504','FEAS507','FEAS509','FEAS512','FEAS514','FEAS516','FEAS519','FEAS521','FEAS524','FEAS526'],range(24,265,24)))


def decode(p,v,*,source=None,image=None,save_review=True):
    page=v['pages'][0];w,h=page['width'],page['height'];src=source
    assert hashlib.sha256(src.read_bytes()).hexdigest()==v['source_sha256']
    assert hashlib.sha256((image or REPO/page['image_path']).read_bytes()).hexdigest()==page['image_sha256']
    paths=a.read_vectors(src,w,h);boxes=a.frames(paths,w,h);assert len(boxes)==2
    symbols,excluded=a.symbols(paths,boxes)
    fonts=Counter(round(g['h'],2) for g in a.glyphs(paths) if g['width']==1.57 and a.inside(g['bounds'],boxes[1]))
    font=fonts.most_common(1)[0][0]
    # Small edge contours bend around a number printed just beyond the curve.
    # The native path-order and glyph-between-dashes checks still bind the gap.
    levels,diag=a.dashed_temperature(paths,boxes[1],font,1.57,3,excluded,stamp_tolerance=1.3,stamp_gap_limit=3.6)
    assert diag['unassigned_groups']==0 and levels
    upper={'pressure_hpa':500,'forecast_hour':HOURS[p['code'].split('/')[-1]],'bounds':a.rounded([boxes[0][:2],boxes[0][2:]])[0]+a.rounded([boxes[0][:2],boxes[0][2:]])[1],
           'levels':[],'troughs':[],'ridges':[],'positive_vorticity_rectangles':[[round(q,2)for q in r]for r in a.hatch(paths,boxes[0])]}
    lower={'pressure_hpa':850,'forecast_hour':upper['forecast_hour'],'bounds':[round(x,2)for x in boxes[1]],'levels':levels,'troughs':[],'ridges':[],
           'temperature_interval_c':3,'temperature_label_interval_c':6,'cold_thresholds':[0,-3,-6,-9,-12],
           'temperature_trace':{'method':'native_regular_dash_connectivity','dash_length_px':diag['native_dash_length_px'],
                                'numeric_label_font_px':font,'labels_read':diag['labels'],'unassigned_groups':0,
                                'frame_margin_px':round(font+2*diag['native_dash_length_px'],2)}}
    lower['cold_bands']=json.loads(subprocess.run(['node',str(HERE/'fills.js')],input=json.dumps(lower),text=True,capture_output=True,check=True).stdout)
    assert upper['positive_vorticity_rectangles'] and symbols
    data={'schema_version':1,'status':'EXPERIMENTAL_UNVERIFIED','operationally_approved':False,'reference_axes_used':False,
          'feas_forecast':True,'product':p['code'].split('/')[-1],'variant':v['id'],'source_sha256':v['source_sha256'],
          'image_sha256':page['image_sha256'],'width':w,'height':h,'panels':[upper,lower],'symbols':symbols}
    return data
