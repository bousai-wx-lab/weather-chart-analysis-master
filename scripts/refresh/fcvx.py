"""Read signed deviation fields and original H/L glyphs from FCVX plates."""
from hashlib import sha256
from io import BytesIO
import numpy as np
from PIL import Image
from scipy import ndimage as nd
from scipy.signal import fftconvolve


PRODUCTS = ("fcvx11", "fcvx12", "fcvx24")


WARM = (235, 65, 65, 80)


COLD = (43, 100, 225, 80)


SYMBOL_COLORS = {"H": (37, 99, 235, 255), "L": (220, 38, 38, 255)}


def series(ink):
    if ink.shape != (2803, 2048):
        raise ValueError("Unexpected FCVX24 plate size")
    result = np.zeros((*ink.shape, 4), np.uint8)
    yy, xx = np.mgrid[-3:4, -3:4]
    disk = xx**2 + yy**2 <= 10
    panels = [(207, y) for y in (225, 659, 1093, 1527, 1962, 2396)]
    panels += [(1158, y) for y in (225, 659, 1093, 1527)]
    for left, top in panels:
        zero = (ink[top+149:top+163, left+20:left+647].sum(axis=1) > 600).nonzero()[0]
        if len(zero) != 3:
            raise ValueError("FCVX24 zero line missing")
        zero = top + 149 + zero[1]
        x0, y0 = left + 18, top + 3
        plot = ink[y0:top+309, x0:left+650]
        labels, _ = nd.label(nd.binary_opening(plot, structure=disk), np.ones((3, 3)))
        lines = sorted((box[1].start, box[1].stop, i)
                       for i, box in enumerate(nd.find_objects(labels), 1)
                       if box[1].stop - box[1].start >= 40)
        if not lines or lines[0][0] > 20 or lines[-1][1] < 605:
            raise ValueError("FCVX24 mean curve is ambiguous")
        curve = {}
        for start, stop, label in lines:
            for x in range(start, stop):
                rows = np.flatnonzero(labels[:, x] == label)
                if x in curve or not len(rows) or np.ptp(rows) > 36:
                    raise ValueError("FCVX24 mean curve is ambiguous")
                curve[x] = y0 + round(float(np.median(rows)))
        for (_, end, _), (start, _, _) in zip(lines, lines[1:]):
            # The mean can leave the printed range and return across the same
            # frame edge. Color the plotted extent without extrapolating values.
            above = max(curve[end-1], curve[start]) <= y0 + 7
            below = min(curve[end-1], curve[start]) >= y0 + plot.shape[0] - 8
            if start <= end or not (above or below):
                raise ValueError("FCVX24 mean curve is discontinuous")
            edge = y0 if above else y0 + plot.shape[0] - 1
            curve.update(dict.fromkeys(range(end, start), edge))
        for x, y in curve.items():
            if y < zero:
                result[y:zero, x0+x] = WARM
            elif y > zero:
                result[zero+1:y+1, x0+x] = COLD
    return result


def vertical_dashes(ink, minimum, maximum):
    dashes = np.zeros(ink.shape, bool)
    for x in range(ink.shape[1]):
        padded = np.r_[False, ink[:, x], False].astype(np.int8)
        changes = np.diff(padded)
        for start, end in zip(np.flatnonzero(changes == 1), np.flatnonzero(changes == -1)):
            if minimum <= end - start <= maximum:
                dashes[start:end, x] = True
    return dashes


def hatch_columns(dashes, nominal_pitch):
    height, width = dashes.shape
    support = dashes.sum(axis=0) / height
    # A true printing phase repeats across the frame, including over coastlines.
    positions = np.arange(-1, int(width / nominal_pitch) + 2)
    best = None
    for pitch in np.linspace(nominal_pitch - .10, nominal_pitch + .10, 31):
        for phase in np.arange(0, pitch, .2):
            xs = np.rint(phase + pitch * positions).astype(int)
            xs = xs[(xs >= 0) & (xs < width)]
            score = np.maximum(support[xs] - np.median(support), 0).mean()
            if best is None or score > best[0]:
                best = score, xs
    if best[0] < .018:
        raise ValueError("The native FCVX anomaly hatching could not be identified")
    # Allow the one-pixel phase changes introduced by raster rounding.
    return np.array([
        max(range(max(0, x-1), min(width, x+2)), key=lambda i: (support[i], -abs(x-i)))
        for x in best[1]
    ])


def hatch_region(ink, pitch, dash_lengths, period):
    dashes = vertical_dashes(ink, *dash_lengths)
    xs = hatch_columns(dashes, pitch)
    samples = dashes[:, xs]
    nearby = nd.maximum_filter1d(samples, size=period+1, axis=0)
    neighbors = np.pad(nearby, ((0, 0), (1, 1)))
    samples &= neighbors[:, :-2] | neighbors[:, 2:]
    samples = nd.binary_closing(samples, structure=np.ones((period+1, 1)), border_value=0) | samples
    # Ink crossing a dash can extend the black run. Recover missing samples
    # where both adjacent hatch lines support the same side.
    samples[:, 1:-1] |= samples[:, :-2] & samples[:, 2:]
    # Bridge an interruption caused by a thick overprinted contour or meridian.
    samples[:, 2:-2] |= samples[:, :-4] & samples[:, 4:]
    distances = np.column_stack([
        nd.distance_transform_edt(col) - nd.distance_transform_edt(~col)
        for col in samples.T
    ])
    yy, xx = np.indices(ink.shape)
    xp = np.interp(xx[0], xs, np.arange(len(xs)))
    return nd.map_coordinates(distances, [yy, np.broadcast_to(xp, yy.shape)], order=1) > 0


def glyph_templates():
    """The original serif H/L type on these two monthly plates."""
    for height in (12, 13, 14):
        for left in (1, 2):
            for width in (12, 13, 14):
                for right in (1, 2):
                    for inset in (1, 2):
                        h = np.zeros((height, width), bool)
                        h[:, 1:1+left] = h[:, -inset-right:-inset] = True
                        h[[0, -1], :left+3] = h[[0, -1], -inset-right-2:] = True
                        for bar in (height//2-1, height//2):
                            cross = h.copy()
                            cross[bar, 1:width-inset] = True
                            yield "H", cross
            for width in (9, 10, 11):
                l = np.zeros((height, width), bool)
                l[:, 2:2+left] = l[-1, :] = l[0, :left+3] = True
                l[-4:-1, -1] = True
                yield "L", l


def paint_glyphs(ink, output):
    candidates = []
    for letter, glyph in glyph_templates():
        black = fftconvolve(ink, glyph[::-1, ::-1], mode="valid") / glyph.sum()
        white = fftconvolve(~ink, (~glyph)[::-1, ::-1], mode="valid") / (~glyph).sum()
        for y, x in zip(*np.where((black > .91) & (white > .75))):
            if letter == "L":
                h, w = glyph.shape
                # An H's right stem can extend just outside the L template.
                if (ink[y+2:y+h-4, x+6:x+w+4].sum(axis=0) >= h-7).any():
                    continue
            candidates.append((letter == "H", black[y, x]+white[y, x], y, x, letter, glyph))
    occupied = np.zeros(ink.shape, bool)
    counts = {"H": 0, "L": 0}
    for _, _, y, x, letter, glyph in sorted(candidates, key=lambda item: (not item[0], -item[1])):
        h, w = glyph.shape
        box = np.s_[y:y+h, x:x+w]
        if occupied[box].any():
            continue
        occupied[box] = True
        output[box][ink[box] & glyph] = SYMBOL_COLORS[letter]
        counts[letter] += 1
    return counts


def maps(ink, geography, product, repo):
    anomaly = np.zeros((*ink.shape, 4), np.uint8)
    symbols = np.zeros_like(anomaly)
    for i, panel in enumerate(geography["panels"]):
        x, y, r, b = panel["bounds"]
        box = np.s_[y+1:b-1, x+1:r-1]
        if product == "fcvx11" and i < 4:
            pattern = (8.46, (2, 5), 5) if i < 2 else (4.986, (2, 4), 4)
        else:
            pattern = (9.42 if y < 400 else 10.05, (8, 15), 15)
        negative = hatch_region(ink[box], *pattern)
        anomaly[box] = WARM
        anomaly[box][negative] = COLD
        if product == "fcvx11" and i == 3:
            mask = geography["mask"]
            raw = (repo / mask["path"]).read_bytes()
            if sha256(raw).hexdigest() != mask["sha256"]:
                raise ValueError("FCVX11 SST coastline mask mismatch")
            land = np.asarray(Image.open(BytesIO(raw)).getchannel("A")) > 0
            if land.shape != ink.shape:
                raise ValueError("FCVX11 SST coastline dimensions mismatch")
            anomaly[box][land[box]] = 0
        counts = paint_glyphs(ink[box], symbols[box]) if product != "fcvx11" or i >= 4 else {}
        print(product, i+1, f"negative={negative.mean():.1%}", counts)
    return {"anomaly": anomaly, "symbols": symbols}


def png_bytes(mask):
    output = BytesIO()
    Image.fromarray(mask).save(output, format="PNG", optimize=True)
    return output.getvalue()
