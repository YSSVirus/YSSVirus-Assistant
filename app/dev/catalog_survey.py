"""Read-only survey of GGUF repos on Hugging Face for refreshing models-catalog.json.

Usage: python dev/catalog_survey.py owner/repo [owner/repo ...]  -> one JSON line per repo: arch, params, quants and sizes."""
import json, re, sys, urllib.request
from collections import defaultdict

REPOS = sys.argv[1:]
PREF = ["UD-Q4_K_XL", "Q4_K_M", "Q4_0", "MXFP4", "Q4_K_S", "IQ4_XS", "Q5_K_M", "Q8_0", "F16", "BF16"]
QRX = re.compile(r"(?:^|[-_.])((?:UD-)?(?:I?Q\d[\w]*|F16|BF16|F32|MXFP4\w*))$", re.I)


def get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "model-survey"}), timeout=60) as r:
        return json.load(r)


for repo in REPOS:
    try:
        info = get(f"https://huggingface.co/api/models/{repo}?expand[]=gguf&expand[]=cardData&expand[]=lastModified")
        tree = get(f"https://huggingface.co/api/models/{repo}/tree/main?recursive=true")
    except Exception as e:
        print(f"{repo}: ERROR {e}")
        continue
    g = info.get("gguf") or {}
    quants = defaultdict(int)
    mmproj = []
    for f in tree:
        p = f.get("path", "")
        if f.get("type") != "file" or not p.lower().endswith(".gguf"):
            continue
        name = p.rsplit("/", 1)[-1]
        if "mmproj" in name.lower():
            mmproj.append(f"{name}:{round(f.get('size', 0) / 1e9, 2)}")
            continue
        stem = re.sub(r"-\d{5}-of-\d{5}$", "", name[:-5])
        m = QRX.search(stem)
        q = m.group(1) if m else stem
        quants[q] += f.get("size", 0)
    pick = next((q for pp in PREF for q in quants if q.upper() == pp.upper()), None)
    lic = (info.get("cardData") or {}).get("license")
    print(json.dumps({"repo": repo, "arch": g.get("architecture"), "total": g.get("total"),
                      "ctx": g.get("context_length"), "license": lic, "modified": (info.get("lastModified") or "")[:10],
                      "pick": pick, "pick_gb": round(quants.get(pick, 0) / 1e9, 1) if pick else None,
                      "quants": {k: round(v / 1e9, 1) for k, v in sorted(quants.items())},
                      "mmproj": mmproj[:3]}))
