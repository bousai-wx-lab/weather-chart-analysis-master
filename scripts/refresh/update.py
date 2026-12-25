"""Prepare source-bound analyzed charts in an isolated release worktree."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from hashlib import sha256
from importlib import import_module
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

import numpy as np
from PIL import Image
import pypdfium2 as pdfium

import fcvx
import native as analysis
from printed_identity import read_printed, verify_printed

OBSERVATIONS = {
    "aupq35": (300, 500),
    "aupq78": (700, 850),
    "axfe578": (500, 850),
    "feas-feas50": (500, 850),
}
SOURCE_PATH = re.compile(r"/(?:bosai/numericmap/(?:data/[a-z]+/)?|cpd/data/longfcst/fax/)[a-z0-9_]+\.(?:pdf|png)")
SOURCE_HOSTS = {"www.jma.go.jp", "www.data.jma.go.jp"}
FORECAST_DECODERS = {**dict.fromkeys(("fxfe5782", "fxfe5784", "fxfe577"), "fxfe_temperature"),
                     **dict.fromkeys(("fxfe502", "fxfe504", "fxfe507"), "fxfe_surface"),
                     **{f"feas{hour}-feas5{hour}": "feas"
                        for hour in ("02", "04", "07", "09", "12", "14", "16", "19", "21", "24", "26")},
                     **dict.fromkeys(("fupa252", "fupa302", "fupa402", "fupa502"), "fupa"),
                     "fxjp854": "fxjp", "aupa20": "aupa20", "aupa25": "aupa25", "aupn30": "aupa25"}
ENSEMBLE_PRODUCTS = set(fcvx.PRODUCTS) | {"fefe19"}
SUPPORTED_PRODUCTS = set(OBSERVATIONS) | ENSEMBLE_PRODUCTS | set(FORECAST_DECODERS)


def read(path):
    return json.loads(path.read_text())


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def digest(data):
    return sha256(data).hexdigest()


def clean_png(image):
    output = BytesIO()
    clean = Image.frombytes("RGB", image.size, image.convert("RGB").tobytes())
    clean.save(output, format="PNG")
    return output.getvalue()


def source_url(url):
    location = urlsplit(url)
    if (location.scheme != "https" or location.netloc not in SOURCE_HOSTS
            or not SOURCE_PATH.fullmatch(location.path) or location.query or location.fragment):
        raise ValueError("unexpected chart source address")
    return location.path.rsplit("/", 1)[-1]


def collect(repo, directory, products):
    """Check the current official files for the requested products, by bytes."""
    catalog = read(repo / "chart-catalog.json")
    for name in ("sources", "images"):
        (directory / name).mkdir()
    requests = []
    for product in catalog["products"]:
        if product["id"] not in products:
            continue
        seen = {v["source_sha256"] for v in product["variants"]}
        for url in sorted({v["source_url"] for v in product["variants"]}):
            requests.append((product["id"], url, seen))

    def fetch(request):
        product, url, seen = request
        try:
            name = source_url(url)
            with urlopen(Request(url, headers={"Cache-Control": "no-cache"}), timeout=25) as response:
                if response.geturl() != url:
                    raise ValueError("unexpected chart source redirect")
                data = response.read(12 * 1024 * 1024 + 1)
                modified = response.headers["Last-Modified"]
            signature = b"%PDF-" if name.endswith(".pdf") else b"\x89PNG\r\n\x1a\n"
            if len(data) > 12 * 1024 * 1024 or not data.startswith(signature) or not modified:
                raise ValueError("unexpected chart source content")
            checksum = digest(data)
            if checksum in seen:
                return {"product": product, "url": url, "unchanged": True}
            (directory / "sources" / name).write_bytes(data)
            return {"product": product, "url": url, "name": name, "sha256": checksum, "last_modified": modified,
                    "retrieved_at": datetime.now(timezone.utc).isoformat()}
        except (OSError, ValueError) as error:
            return {"product": product, "url": url, "error": str(error)}

    with ThreadPoolExecutor(max_workers=5) as pool:
        records = list(pool.map(fetch, requests))
    pending = []
    for record in records:
        if record.get("error"):
            print("Held", record["product"], "原図を取得できません", flush=True)
        if "name" not in record:
            continue
        source = directory / "sources" / record["name"]
        try:
            if source.suffix == ".pdf":
                with pdfium.PdfDocument(source) as document:
                    if len(document) != 1:
                        raise ValueError("unexpected page count")
                    page = document[0]
                    width, height = page.get_size()
                    if not (300 <= width <= 1200 and 300 <= height <= 1200):
                        raise ValueError("unexpected PDF dimensions")
                    image = page.render(scale=2048/width).to_pil().convert("RGB")
            else:
                with Image.open(source) as original:
                    if original.width * original.height > 10_000_000:
                        raise ValueError("unexpected PNG dimensions")
                    image = original.convert("RGB")
            (directory / "images" / source.with_suffix(".png").name).write_bytes(clean_png(image))
            pending.append(record)
        except (OSError, ValueError) as error:
            print("Held", record["product"], str(error), flush=True)
    write(directory / "sources.json", pending)
    print(f"Checked {len(records)} official files; {len(pending)} changed", flush=True)
    return bool(pending)


def validate_frame(ink, bounds):
    left, top, right, bottom = bounds
    edges = (ink[top-2:top+3, left:right].mean(axis=1),
             ink[bottom-2:bottom+3, left:right].mean(axis=1),
             ink[top:bottom, left-2:left+3].mean(axis=0),
             ink[top:bottom, right-2:right+3].mean(axis=0))
    if any(not edge.size or edge.max() < .98 for edge in edges):
        raise ValueError("printed map frame does not match the registered plate")


def monthly_masks(image, product, geography, repo):
    ink = np.asarray(image.convert("L")) < 128
    if product == "fcvx24":
        return {"anomaly": fcvx.series(ink)}
    if image.size != (geography["width"], geography["height"]):
        raise ValueError("monthly plate dimensions have changed")
    for panel in geography["panels"]:
        validate_frame(ink, panel["bounds"])
    return fcvx.maps(ink, geography, product, repo)


def weekly_masks(image, geography, repo):
    import weekly as printed

    if image.size != (geography["width"], geography["height"]):
        raise ValueError("weekly plate dimensions have changed")
    gray = np.asarray(image.convert("L"))
    panels = geography["panels"]
    if len(panels) != 6:
        raise ValueError("unexpected weekly map layout")
    ink = gray < 128
    for panel in panels:
        validate_frame(ink, panel["bounds"])
    rain, coverage = printed.rain(gray, panels)
    if any(row["colored_point_fraction"] < .95 for row in coverage):
        raise ValueError("the precipitation mask missed printed stippling")
    projection = read(repo / "land-sea.json")["projection"]
    symbols = np.zeros_like(rain)
    letters = set()
    with ThreadPoolExecutor(max_workers=4) as pool:
        for layer, records in pool.map(lambda panel: printed.hollow_symbols(gray, [panel], projection), panels):
            opaque = layer[:, :, 3] > 0
            symbols[opaque] = layer[opaque]
            letters.update(record["letter"] for record in records)
    if letters != {"H", "L"}:
        raise ValueError("both types of pressure-center symbol could not be confirmed")
    return {"precipitation": rain, "symbols": symbols}


def printed_frames(repo, product, source, page, geography):
    from printed_identity import PANEL_HOURS

    code = product["id"]
    if code == "fefe19":
        reference = next(s for s in geography["selections"] if s["variant"] == "fefe19-20261005")
        return [panel["bounds"] for panel in reference["panels"]]
    if code not in PANEL_HOURS and not (code.startswith("feas") and code != "feas-feas50"):
        return ()
    paths = analysis.read_vectors(source, page["width"], page["height"])
    if code.startswith("fxfe") or code == "fxjp854":
        from fxfe_surface import frames
        return frames(paths, page["width"], page["height"])
    return analysis.frames(paths, page["width"], page["height"])


def observation_data(source, selected, page, product):
    code = product["id"]
    paths = analysis.read_vectors(source, page["width"], page["height"])
    boxes = analysis.frames(paths, page["width"], page["height"])
    if len(boxes) != 2:
        raise ValueError("expected two native weather map frames")
    symbols, used = analysis.symbols(paths, boxes)
    panels = []
    for box, pressure in zip(boxes, OBSERVATIONS[code], strict=True):
        panel = {"pressure_hpa": pressure, "bounds": box, "levels": [], "troughs": [], "ridges": []}
        if code == "aupq78":
            panel["wet_rectangles"] = analysis.wet(paths, box)
        if code in {"axfe578", "feas-feas50"} and pressure == 500:
            panel["positive_vorticity_rectangles"] = analysis.hatch(paths, box)
        if code == "axfe578" and pressure == 850:
            panel.update(ascent_rectangles=analysis.hatch(paths, box), vertical_velocity_pressure_hpa=700)
        if code == "aupq35" and pressure == 300:
            panel["levels"] = analysis.stamps300(paths, box)
        elif code.startswith("aupq") or pressure == 850:
            font, stroke = {"aupq35": (22.44, 1.57), "aupq78": (22.44, 1.57),
                            "axfe578": (34.83, 3.14), "feas-feas50": (24.01, 1.57)}[code]
            panel["levels"], _ = analysis.temperature(
                paths, box, font, stroke, 6 if pressure == 700 else 3, used, interleaved=code == "feas-feas50",
            )
        if pressure in (700, 850) and panel["levels"]:
            panel["cold_thresholds"] = [-15, -18, -21, -24, -27] if pressure == 700 else [0, -3, -6, -9, -12]
            panel["cold_bands"] = analysis.cold_rings(panel)
        if code == "feas-feas50" and pressure == 850:
            panel["axis_pressure_hpa"] = 0
        panels.append(panel)
    if not symbols and not any(p["levels"] or p.get("positive_vorticity_rectangles") for p in panels):
        raise ValueError("no printed analysis layers identified")
    data = {"schema_version": 1, "status": "EXPERIMENTAL_UNVERIFIED", "operationally_approved": False,
            "reference_axes_used": False, "printed_only": True, "product": product["code"].split("/")[-1],
            "variant": selected["id"], "source_sha256": selected["source_sha256"], "image_sha256": page["image_sha256"],
            "width": page["width"], "height": page["height"], "panels": panels, "symbols": symbols}
    return data


@lru_cache(maxsize=None)
def decoder(name):
    return import_module(name).decode


def forecast_data(source, image, variant, page, product):
    name = FORECAST_DECODERS[product["id"]]
    decode = decoder(name)
    if name == "fxjp":
        return decode(variant, source=source, image=image)
    if name == "aupa20":
        try:
            return decode(variant, source=source, image=image, save_review=False)
        except (ValueError, AssertionError):
            return decode(variant, source=source, image=image, save_review=False, temperature_only=True)
    if name == "aupa25":
        args = (variant, product["code"], 300 if product["id"] == "aupn30" else 250)
        try:
            return decode(*args, source=source, image=image, save_review=False)
        except (AssertionError, ValueError):
            return decode(*args, source=source, image=image, save_review=False, temperature_only=True)
    if name == "fxfe_temperature":
        return decode(product, variant, source=source, image=image, allow_partial=True)
    if name == "fupa":
        try:
            return decode(product, variant, source=source, image=image, save_review=False)
        except (ValueError, AssertionError):
            return decode(product, variant, source=source, image=image, save_review=False, temperature_only=True)
    extra = {"save_review": False} if name == "feas" else {}
    return decode(product, variant, source=source, image=image, **extra)


def validate_snapshot(repo, product, variant, page, data):
    status = subprocess.run(
        ["node", "-e", """
const [product,variant,page,data]=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
global.ChartAnalysis=require('./analysis.js');
try {
  require('./snapshot-analysis.js').validate(data,{product,variant,page},'bousai-wx-lab.github.io');
} catch(error) {
  process.stderr.write(error.message);
  process.exitCode=1;
}
"""],
        input=json.dumps([{"code": product["code"]}, variant, page, data]),
        text=True, cwd=repo, capture_output=True, timeout=20,
    )
    if status.returncode:
        message = status.stderr.splitlines()[0] if status.stderr else ""
        raise ValueError(f"chart display validation rejected the analysis: {message}")


def register_png(repo, allow, name, raw, size):
    sha = digest(raw)
    binary = allow["allowed_binary_assets"]
    existing = next((record["path"] for record in binary if record["sha256"] == sha), None)
    if existing:
        return existing
    (repo / name).write_bytes(raw)
    binary.append({"path": name, "bytes": len(raw), "sha256": sha, "mime_type": "image/png",
                   "width": size[0], "height": size[1], "bit_depth": raw[24], "color_type": raw[25]})
    allow["allowed_files"].append(name)
    return name


def package(repo, collected, products):
    catalog = read(repo / "chart-catalog.json")
    geography = read(repo / "geography-catalog.json")
    ensemble = read(repo / "ensemble-coloring.json")
    allow = read(repo / "release-allowlist.json")
    now = datetime.now(timezone.utc).isoformat()
    selected_products = set(products)
    records = read(collected / "sources.json")
    added = []
    for product in catalog["products"]:
        code = product["id"]
        if code not in selected_products:
            continue
        new = []
        seen = {variant["source_sha256"] for variant in product["variants"]}
        latest = max((datetime.strptime(v["label"], "%Y-%m-%d %H:%M UTC").replace(tzinfo=timezone.utc)
                      for v in product["variants"] if re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2} UTC", v["label"])),
                     default=datetime.min.replace(tzinfo=timezone.utc))
        rows = [row for row in records
                if row["product"] == code and row.get("name") and row["sha256"] not in seen]
        for row in rows:
            source = collected / "sources" / row["name"]
            if digest(source.read_bytes()) != row["sha256"]:
                raise ValueError("source changed after collection")
            image_path = collected / "images" / source.with_suffix(".png").name
            vid = source.stem.replace("_", "-") + "-" + row["sha256"][:12]
            with Image.open(image_path) as image:
                raw = clean_png(image)
                page = {"number": 1, "width": image.width, "height": image.height, "image_sha256": digest(raw)}
                try:
                    if code not in SUPPORTED_PRODUCTS:
                        print("Held", code, "基準時刻未確認", "解析層の読取り未対応", flush=True)
                        continue
                    boxes = printed_frames(repo, product, source, page, geography)
                    time = verify_printed(product, row, read_printed(image, product, boxes))
                except (ValueError, OSError, subprocess.SubprocessError) as error:
                    print("Held", code, "初期値・予報時間を確認できない層", str(error), flush=True)
                    continue
                # The service keeps separate 00/12 UTC slots. The earlier slot
                # may still be added when it arrives alongside the newest one.
                if time < latest - timedelta(hours=12):
                    print("Held", code, "source timestamp is older than the published slots", flush=True)
                    continue
                label = time.strftime("%Y-%m-%d %H:%M UTC")
                retrieved = row.get("retrieved_at") or datetime.fromtimestamp(source.stat().st_mtime, timezone.utc).isoformat()
                variant = {"id": vid, "label": label, "source_url": row["url"], "source_sha256": row["sha256"],
                           "retrieved_at": retrieved, "features": "manual", "pages": [page]}
                registration = {"product": code, "variant": vid, "page": 1, "source_sha256": row["sha256"],
                                **{key: page[key] for key in ("image_sha256", "width", "height")}}
                try:
                    if code in ENSEMBLE_PRODUCTS:
                        base_id = "fefe19-20261005" if code == "fefe19" else f"{code}-12-20261005"
                        base = deepcopy(next(item for item in geography["selections"]
                                             if item["variant"] == base_id))
                        masks = weekly_masks(image, base, repo) if code == "fefe19" else monthly_masks(image, code, base, repo)
                        if not all(np.any(mask[:, :, 3]) for mask in masks.values()):
                            raise ValueError("empty expected coloring layer")
                        encoded_masks = {layer: fcvx.png_bytes(mask) for layer, mask in masks.items()}
                        mask_hashes = {digest(data) for data in encoded_masks.values()}
                        existing_hashes = {record["sha256"] for record in allow["allowed_binary_assets"]}
                        if len(mask_hashes) != len(encoded_masks) or mask_hashes & existing_hashes:
                            raise ValueError("duplicate coloring mask needs a source-bound asset registration")
                        layers = {}
                        for layer, data in encoded_masks.items():
                            name = register_png(repo, allow, f"assets/ensemble/{vid}-{layer}.png", data, image.size)
                            layers[layer] = {"path": name, "sha256": digest(data), "width": image.width, "height": image.height}
                        registration.update({key: base[key] for key in ("panels", "mask") if key in base})
                        ensemble["selections"].append({**{key: registration[key] for key in
                            ("product", "variant", "page", "source_sha256", "image_sha256", "width", "height")}, "layers": layers})
                    else:
                        if code in OBSERVATIONS:
                            data = observation_data(source, variant, page, product)
                        else:
                            clean = collected / "images" / f"{vid}-clean.png"
                            clean.write_bytes(raw)
                            try:
                                data = forecast_data(source, clean, variant, page, product)
                            finally:
                                clean.unlink()
                        name = f"assets/analysis/{vid}.json"
                        encoded = (json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
                        variant.update(features="experimental-snapshot", analysis_path=name, analysis_sha256=digest(encoded))
                        validate_snapshot(repo, product, variant, page, data)
                        (repo / name).write_bytes(encoded)
                        allow["allowed_files"].append(name)
                        allow["large_text_files"][name] = len(encoded)
                        registration["panels"] = []
                    name = register_png(repo, allow, f"assets/charts/{vid}-p1.png", raw, image.size)
                    page["image_path"] = name
                    geography["selections"].append(registration)
                    new.append(variant)
                    added.append(vid)
                    print("Analyzed", code, label, flush=True)
                    if code not in ENSEMBLE_PRODUCTS:
                        print("Held layers", code, label, "トラフ・リッジ・推定強風軸", flush=True)
                        for panel in data["panels"]:
                            if data.get("color_only") and not panel["levels"]:
                                print("Held layers", code, label, panel["pressure_hpa"], panel.get("forecast_hour"), "等温線", flush=True)
                        if code == "aupa20" and data.get("printed_only"):
                            print("Held layers", code, label, "圏界面・風速", flush=True)
                        if code in ("aupa25", "aupn30") and data.get("printed_only"):
                            print("Held layers", code, label, "等風速線・風速帯", flush=True)
                except (AssertionError, ValueError, IndexError, subprocess.CalledProcessError) as error:
                    summary = str(error).splitlines()[:1]
                    print("Held", code, label, "解析層", type(error).__name__, " ".join(summary)[:180], flush=True)
        if new:
            # Keep the newest issue selected even when an earlier 00/12 UTC slot
            # arrives late. Preserve the order of the original reference charts.
            added_before = [variant for variant in product["variants"]
                            if variant["id"].endswith("-" + variant["source_sha256"][:12])]
            historical = [variant for variant in product["variants"] if variant not in added_before]
            product["variants"] = sorted(new + added_before, key=lambda variant: variant["label"], reverse=True) + historical
    if not added:
        return
    catalog["compiled_at"] = now
    write(repo / "chart-catalog.json", catalog)
    write(repo / "ensemble-coloring.json", ensemble)
    write(repo / "geography-catalog.json", geography)
    for name in ("chart-catalog.json", "geography-catalog.json", "ensemble-coloring.json"):
        size = (repo / name).stat().st_size
        if size > allow["max_file_bytes"]:
            allow["large_text_files"][name] = size
    allow["allowed_files"].sort()
    write(repo / "release-allowlist.json", allow)
    ignore = repo / ".gitignore"
    old = ignore.read_text()
    existing = set(old.splitlines())
    ignore.write_text(old + "".join(f"!{name}\n" for name in allow["allowed_files"] if f"!{name}" not in existing))
    print(f"Analyzed sources added: {len(added)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("repository", type=Path)
    parser.add_argument("collection", type=Path)
    parser.add_argument("products", nargs="*")
    parser.add_argument("--collect", action="store_true", help="fetch only this update's official source files first")
    args = parser.parse_args()
    repo, collection = args.repository.resolve(), args.collection.resolve()
    catalog_products = {product["id"] for product in read(repo / "chart-catalog.json")["products"]}
    products = set(args.products) or catalog_products
    if not products <= catalog_products:
        parser.error("unsupported analysis product")
    if not args.collect or collect(repo, collection, products):
        package(repo, collection, products)
