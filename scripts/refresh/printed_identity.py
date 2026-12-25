"""Read the published plate's identity and forecast times from its ink."""

from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from io import BytesIO
import re
import subprocess
import unicodedata

from PIL import Image, ImageOps


PANEL_HOURS = {
    "fxfe502": (12, 24, 12, 24), "fxfe504": (36, 48, 36, 48), "fxfe507": (72, 72),
    "fxfe5782": (12, 24, 12, 24), "fxfe5784": (36, 48, 36, 48), "fxfe577": (72, 72),
    "fxjp854": (12, 24, 36, 48),
    "fefe19": (72, 96, 120, 144, 168, 192),
}
FEAS_HOURS = dict(zip(("502","504","507","509","512","514","516","519","521","524","526"), range(24,265,24)))
STAMP = re.compile(r"(?<!\d)([0-3]\d)\s*(00|12)\s*00\s*(?:UTC|Z)\s+([A-Z]{3})\s+(20\d\d)\b")
MONTHLY = re.compile(r"(20\d\d)\s*[./]\s*(\d{1,2})\s*[./]\s*(\d{1,2})\s*[./]\s*(00|12)\s*UTC")


def normalized(text):
    return unicodedata.normalize("NFKC", text).upper()


def read_crop(image, box, languages="eng", mode=6, *, scale=2, alphabet=None):
    left, top, right, bottom = (round(n) for n in box)
    cut = image.crop((max(0, left), max(0, top), min(image.width, right), min(image.height, bottom))).convert("L")
    if cut.width <= 0 or cut.height <= 0:
        raise ValueError("印字欄の位置を確認できません")
    # A tight crop with white padding keeps map lines out of the OCR input.
    cut = ImageOps.expand(cut.resize((cut.width*scale, cut.height*scale), Image.Resampling.LANCZOS), border=16, fill=255)
    payload = BytesIO()
    cut.save(payload, format="PNG")
    command = ["tesseract", "stdin", "stdout", "-l", languages, "--psm", str(mode)]
    if alphabet:
        command.extend(["-c", "tessedit_char_whitelist=" + alphabet])
    result = subprocess.run(command,
                            input=payload.getvalue(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            check=True, timeout=20)
    return normalized(result.stdout.decode())


def read_identity_lines(image, code_box, date_box, reference_height, *, date_mode=7):
    def scale_box(box):
        x1, y1, x2, y2 = box
        return (x1*image.width/2048, y1*image.height/reference_height,
                x2*image.width/2048, y2*image.height/reference_height)

    code = read_crop(image, scale_box(code_box), mode=7, scale=1,
                     alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")
    stamp = read_crop(image, scale_box(date_box), mode=date_mode, scale=1,
                      alphabet="0123456789ZUTCJANFEBMRPYLGSDOV ")
    return [code, stamp]


def read_printed(image, product, panel_boxes=()):
    width, height = image.size
    code = product["id"]
    if code.startswith("fcvx"):
        return [read_crop(image, (0, 0, width, height*.115), "jpn+eng", 11)], []
    if code == "fefe19":
        title = read_crop(image, (width*.03,height*.14,width*.92,height*.205), mode=7)
        panels = [read_crop(image, (left+(right-left)*.62, bottom-58, right+4, bottom+15), mode=6)
                  for left, _, right, bottom in panel_boxes]
        return [title], panels
    if code == "aupa25":
        return read_identity_lines(image, (1720,1580,1870,1618), (1720,1617,1984,1646), 1760), []
    if code.startswith(("aupa","aupn","fupa")):
        return [read_crop(image, (width*.03,height*.10,width*.27,height*.21)),
                read_crop(image, (width*.81,height*.884,width*.99,height*.98))], []
    titles = (read_identity_lines(image, (24,2250,365,2325), (380,2250,1000,2325), 2353, date_mode=13)
              if code == "fxjp854" else [read_crop(image, (0,height*.915,width*.86,height), mode=11)])
    if panel_boxes and (code in PANEL_HOURS or code.startswith("feas") and code != "feas-feas50"):
        panels = []
        for left, _, right, bottom in panel_boxes:
            depth = height*(.076 if code.startswith("feas") else .025)
            right = right if code == "fxjp854" or code.startswith("feas") else left+(right-left)*.61
            panels.append(read_crop(image, (left-5,bottom+1,right,bottom+depth)))
        return [*titles, *panels], panels
    return titles, []


def printed_codes(product):
    codes = product["code"].upper().split("/")
    # The surface panel uses the short code and the upper panel the long code.
    return {code.replace("O","0") for code in codes}


def verify_printed(product, row, printed):
    title, panels = printed
    code = product["id"]
    title = [normalized(text) for text in title]
    scalar = "\n".join(title)
    if code.startswith("fcvx"):
        # FCVX prints the document and sheet number in Japanese, not the wire ID.
        expected = r"2週間気温予報資料\(4\)" if code == "fcvx24" else rf"1[かカヵヶ箇ケ]月予報資料\({code[-1]}\)"
        if not re.search(expected, re.sub(r"\s+", "", scalar)):
            raise ValueError("資料名と印字された資料番号を確認できません")
    else:
        tokens = set(re.findall(r"\b[A-Z]{4}[A-Z0-9]{2,4}\b",scalar.replace("O","0")))
        if not printed_codes(product) & tokens:
            raise ValueError("印字された画種名を確認できません")
    modified = parsedate_to_datetime(row["last_modified"])
    dates = set()
    for text in title:
        text = re.sub(r"\bVALID\s*[0-3]\d\s*\d{4}\s*(?:UTC|Z)(?:\s+[A-Z]{3}\s+20\d\d)?", "", text)
        for match in STAMP.finditer(text):
            dates.add(datetime.strptime(" ".join(match.groups()), "%d %H %b %Y").replace(tzinfo=timezone.utc))
        for match in MONTHLY.finditer(text):
            dates.add(datetime(*map(int,match.groups()),tzinfo=timezone.utc))
    slot = re.search(r"_(00|12)\.pdf$",row["name"])
    dates = {d for d in dates if modified-timedelta(days=7)<=d<=modified and
             (not slot or d.strftime("%H")==slot[1])}
    if len(dates)!=1:
        raise ValueError("印字された基準時刻を一意に確認できません")
    issue = dates.pop()
    hours = PANEL_HOURS.get(code, ())
    feas = re.fullmatch(r"feas\d{2}-feas(5\d{2})",code)
    if feas:
        hours = (FEAS_HOURS[feas[1]],)*2
    # FUPA has no separate lead stamp. Its exact printed product code identifies
    # the JMA catalog's 24-hour field; the chart has one native panel.
    if hours:
        if len(panels)!=len(hours):
            raise ValueError(f"{issue:%Y-%m-%d %H:%M UTC} 予報パネル数を確認できません")
        for text,hour in zip(panels,hours,strict=True):
            text = normalized(text)
            compact = re.sub(r"\s+","",text)
            valid = (issue+timedelta(hours=hour)).strftime("%d%H%M")
            correct_stamp = re.search(rf"(?<!\d){valid}(?:UTC|Z)",compact)
            correct_hour = feas or re.search(rf"(?<!\d){hour}(?:HRS?PROG|(?<=\d)\b)",compact)
            if code.startswith(("fxfe","fxjp")):
                correct_hour = re.search(rf"\bT\s*[=:~-]?\s*{hour}(?!\d)",text)
            if not correct_stamp or not correct_hour:
                raise ValueError(f"{issue:%Y-%m-%d %H:%M UTC} T+{hour}の印字を確認できません")
    return issue
