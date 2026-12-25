"""Prove that a refresh can only append verified chart data to the release."""

import json
import re
import subprocess
import sys


INDEXES = {".gitignore","chart-catalog.json","ensemble-coloring.json","geography-catalog.json",
           "release-allowlist.json","release-manifest.json"}
NEW_ASSET = re.compile(r"assets/(?:charts/[a-z0-9-]+-[a-f0-9]{12}-p1\.png|analysis/[a-z0-9-]+-[a-f0-9]{12}\.json|ensemble/[a-z0-9-]+-[a-f0-9]{12}-(?:anomaly|symbols|precipitation)\.png)")


def git(*args):
    return subprocess.check_output(["git",*args])


def index(ref, path):
    return json.loads(git("show",f"{ref}:{path}"))


def verified_delta(base, head):
    if not re.fullmatch(r"[a-f0-9]{40}",base) or not (head=="" or re.fullmatch(r"[a-f0-9]{40}",head)):
        raise ValueError("Invalid commit")
    target = head or ""
    commit_args = [base,target] if head else ["--cached",base]
    status = git("diff","--no-renames","--name-status","-z",*commit_args).decode().split("\0")[:-1]
    changed = dict(zip(status[1::2],status[0::2],strict=True))
    new_files = {p for p,k in changed.items() if k=="A" and NEW_ASSET.fullmatch(p)}
    if any(not (mode=="M" and path in INDEXES or path in new_files) for path,mode in changed.items()):
        raise ValueError("Refresh modified a file outside the chart-data boundary")
    if not changed:
        return 0
    old_allow = index(base,"release-allowlist.json")
    new_allow = index(target,"release-allowlist.json")
    lists={"allowed_files","allowed_binary_assets","large_text_files"}
    if {k:v for k,v in old_allow.items() if k not in lists}!={k:v for k,v in new_allow.items() if k not in lists}:
        raise ValueError("Refresh changed the release policy")
    if set(new_allow["allowed_files"])-set(old_allow["allowed_files"])!=new_files or not set(old_allow["allowed_files"])<=set(new_allow["allowed_files"]):
        raise ValueError("Refresh did not preserve the existing allowlist")
    binaries={a["path"]:a for a in new_allow["allowed_binary_assets"]}
    if any(binaries.get(a["path"])!=a for a in old_allow["allowed_binary_assets"]):
        raise ValueError("Refresh changed an approved binary")
    for path,limit in new_allow["large_text_files"].items():
        if path not in (INDEXES | new_files) and old_allow["large_text_files"].get(path)!=limit:
            raise ValueError("Refresh changed an unrelated size allowance")
    old_catalog=index(base,"chart-catalog.json")
    new_catalog=index(target,"chart-catalog.json")
    if {k:v for k,v in old_catalog.items() if k not in ("compiled_at","products")}!={k:v for k,v in new_catalog.items() if k not in ("compiled_at","products")}:
        raise ValueError("Refresh changed chart settings")
    approved = set()
    variants = set()
    additions = 0
    for old,new in zip(old_catalog["products"],new_catalog["products"],strict=True):
        if {k:v for k,v in old.items() if k!="variants"}!={k:v for k,v in new.items() if k!="variants"}:
            raise ValueError("Refresh changed the definition of a product")
        before={v["id"]:v for v in old["variants"]}
        after={v["id"]:v for v in new["variants"]}
        if len(after)!=len(new["variants"]) or any(after.get(k)!=v for k,v in before.items()):
            raise ValueError("Refresh changed a historical chart")
        known={v["source_sha256"] for v in before.values()}
        previous=None
        for variant in new["variants"]:
            source=variant["source_sha256"]
            if variant["id"].endswith("-"+source[:12]):
                if previous is not None and variant["label"]>previous:
                    raise ValueError("Refreshed sources are not ordered latest first")
                previous=variant["label"]
            if variant["id"] in before:
                continue
            if source in known or not variant["id"].endswith("-"+source[:12]):
                raise ValueError("Invalid refreshed source identity")
            known.add(source)
            variants.add((new["id"],variant["id"]))
            additions+=1
            approved.update(p["image_path"] for p in variant["pages"])
            if variant.get("analysis_path"):
                approved.add(variant["analysis_path"])
    for name in ("ensemble-coloring.json","geography-catalog.json"):
        old_data=index(base,name)
        new_data=index(target,name)
        if {k:v for k,v in old_data.items() if k!="selections"}!={k:v for k,v in new_data.items() if k!="selections"}:
            raise ValueError("Refresh changed shared chart rendering settings")
        past=old_data["selections"]
        if new_data["selections"][:len(past)]!=past:
            raise ValueError("Refresh changed historical analysis")
        for row in new_data["selections"][len(past):]:
            if (row["product"],row["variant"]) not in variants:
                raise ValueError("Analysis does not belong to a refreshed chart")
            approved.update(a["path"] for a in row.get("layers",{}).values())
    if not additions or not new_files or not new_files<=approved:
        raise ValueError("Refresh includes unreferenced data or no new source")
    return additions


if __name__=="__main__":
    print(f"Verified newly added charts: {verified_delta(sys.argv[1],sys.argv[2] if len(sys.argv)>2 else '')}")
