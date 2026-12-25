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


PRODUCTS = {'FXFE5782': [12, 24, 12, 24], 'FXFE5784': [36, 48, 36, 48], 'FXFE577': [72, 72]}


def decode(product, variant, *, source=None, image=None, allow_partial=False):
    page = variant['pages'][0]
    filename = product['id'] + ('_00.pdf' if '-00' in variant['id'] else '_12.pdf')
    source = source
    assert hashlib.sha256(source.read_bytes()).hexdigest() == variant['source_sha256']
    assert hashlib.sha256((image or REPO / page['image_path']).read_bytes()).hexdigest() == page['image_sha256']
    w, h = page['width'], page['height']
    raw = a.read_vectors(source, w, h)
    boxes = sorted([a.bounds(p['points']) for p in raw if len(p['points']) == 5
                    and a.bounds(p['points'])[2] - a.bounds(p['points'])[0] > w * .3
                    and a.bounds(p['points'])[3] - a.bounds(p['points'])[1] > h * .25
                    and len(set(round(q[0], 1) for q in p['points'])) == 2], key=lambda b: (round(b[1], 1), b[0]))
    hours = PRODUCTS[product['code']]
    assert len(boxes) == len(hours)
    # Normalize the small paired maps to the same drawing scale as AXFE578.
    factor = 1 if len(boxes) == 2 else 34.83 / 18.24
    paths = [{**p, 'points': [[x * factor, y * factor] for x, y in p['points']], 'width_px': p['width_px'] * factor} for p in raw]
    normboxes = [[v * factor for v in b] for b in boxes]
    # The wider white text halos are excluded; color the black stamp itself.
    stamp_ids = [i for i, p in enumerate(paths) if p['pdf_width'] == 3.14]
    stamps, used = a.symbols([paths[i] for i in stamp_ids], normboxes)
    excluded = {stamp_ids[i] for i in used}
    def points(q): return [[round(x / factor, 2), round(y / factor, 2)] for x, y in q]
    def box(b): return [round(x / factor, 2) for x in b]
    panels = []
    for i, b in enumerate(normboxes):
        pressure = 500 if i < len(boxes) // 2 else 850
        interval = 3 if pressure == 850 else 6
        warm_points=[[(s['bounds'][0]+s['bounds'][2])/2,(s['bounds'][1]+s['bounds'][3])/2] for s in stamps if s['letter']=='W' and a.inside(s['bounds'],b)]
        levels, diagnostics = a.temperature(paths, b, 34.83, 3.14, interval, excluded, forecast=pressure == 850, warm_points=warm_points)
        resolved = len(levels) >= 3 and (pressure == 500 or (
            diagnostics['unassigned_groups'] == 0 and
            all(z['status'] == 'experimental_discrete_contour_order' for z in diagnostics['diagnostics'])
        ))
        if not resolved:
            assert allow_partial, (variant['id'], i, diagnostics)
            levels = []
        for level in levels:
            level['labels'] = [box(z) for z in level['labels']]
            level.pop('label_strokes', None)
            for line in level['lines']:
                line['points'] = points(line['points'])
                line.pop('source_paths', None)
                line.pop('value_origin', None)
        panel = {'pressure_hpa': pressure, 'forecast_hour': hours[i], 'bounds': box(b),
                 'levels': levels, 'troughs': [], 'ridges': [], 'temperature_interval_c': interval,
                 'temperature_label_interval_c': 6}
        rectangles = [box(z) for z in a.hatch(paths, b)]
        assert rectangles, (variant['id'], i, 'missing hatches')
        if pressure == 500:
            panel.update(wet_pressure_hpa=700, wet_rectangles=rectangles)
        else:
            panel.update(vertical_velocity_pressure_hpa=700, ascent_rectangles=rectangles)
            if levels:
                panel['cold_thresholds'] = [0, -3, -6, -9, -12]
                panel['cold_bands'] = a.cold_rings(panel)
        panels.append(panel)
        print(variant['id'], i, pressure, 'levels', [z['temperature_c'] for z in levels], 'hatches', len(rectangles), 'cold', [z['threshold'] for z in panel.get('cold_bands', [])], 'unassigned', diagnostics['unassigned_groups'])
    for stamp in stamps:
        stamp['bounds'] = box(stamp['bounds'])
        for stroke in stamp['strokes']:
            stroke['points'] = points(stroke['points']); stroke['width_px'] /= factor
    return {'schema_version': 1, 'status': 'EXPERIMENTAL_UNVERIFIED', 'operationally_approved': False,
            'reference_axes_used': False, 'color_only': True, 'product': product['code'], 'variant': variant['id'],
            'source_sha256': variant['source_sha256'], 'image_sha256': page['image_sha256'], 'width': w, 'height': h,
            'panels': panels, 'symbols': stamps}
