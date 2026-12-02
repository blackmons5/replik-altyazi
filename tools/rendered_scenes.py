"""Render 36 distinct mapped scenes and feed them through the released OCR and translator."""
import base64
import csv
import gzip
import io
import json
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import textwrap
import unicodedata
from collections import defaultdict
from PIL import Image, ImageDraw, ImageFont


def normalize(text):
    return " ".join(re.findall(r"[^\W_]+",unicodedata.normalize("NFKC",text).casefold()))


def run(app):
    groups = defaultdict(list)
    with gzip.open("translations/third-pass/gta6-tr.csv.gz","rt",encoding="utf-8-sig",newline="") as stream:
        for row in csv.DictReader(stream):
            groups[row["file"]].append(row)
    samples = []
    for file,rows in sorted(groups.items()):
        rng = random.Random(file)
        picked = set()
        for low,high in ((12,32),(32,56),(56,90)):
            choices = [r for r in rows if low<=len(r["text_en"])<high and r["scene"] not in picked]
            row = rng.choice(choices)
            picked.add(row["scene"])
            samples.append(row)
    python = str(app/"local/python.exe")
    processes = []
    def worker(args):
        p = subprocess.Popen([python,"-B","-u",*args],stdin=subprocess.PIPE,stdout=subprocess.PIPE)
        processes.append(p)
        return p
    def ask(p,line):
        p.stdin.write(line+b"\n")
        p.stdin.flush()
        return json.loads(p.stdout.readline())
    details = []
    try:
        ocr = worker([str(app/"ocr/read.py"),"mobile",str(app/"ocr/models")])
        translator = worker([str(app/"local/translate.py")])
        for i,r in enumerate(samples):
            mode = i%3
            image = Image.new("RGB",(920,144),[(32,36,42),(145,151,157),(67,80,64)][mode])
            draw = ImageDraw.Draw(image)
            font = ImageFont.truetype("C:/Windows/Fonts/segoeui.ttf",(22,25,24)[mode])
            draw.multiline_text((460,72),textwrap.fill(r["text_en"],width=54),font=font,fill="white",
                                anchor="mm",align="center",stroke_width=1,stroke_fill="black",spacing=4)
            raw=io.BytesIO()
            image.save(raw,"PNG")
            hits=ask(ocr,base64.b64encode(raw.getvalue()))
            hits.sort(key=lambda h:min(h["points"][1::2]))
            seen=" ".join(h["text"] for h in hits).strip()
            result=ask(translator,json.dumps(dict(line=base64.b64encode(seen.encode()).decode(),local=False,
                       pack=True,script=True,generation=i)).encode())
            details.append(dict(file=r["file"],cue=r["cue"],scene=r["scene"],ocr_exact=normalize(seen)==normalize(r["text_en"]),
                                pack_hit=bool(result.get("text")),target_exact=result.get("text")==r["text_tr"]))
    finally:
        for p in processes:
            p.stdin.close()
            p.wait(timeout=25)
    summary={k:sum(r[k] for r in details) for k in ("ocr_exact","pack_hit","target_exact")}
    summary.update(files=len(groups),samples=len(details))
    Path("translations/third-pass/rendered-scenes.json").write_text(json.dumps(dict(summary=summary,details=details),indent=2),encoding="utf8")
    print(json.dumps(summary),flush=True)
    with open(os.environ["GITHUB_STEP_SUMMARY"],"a",encoding="utf8") as f:
        f.write("Rendered subtitle replay\n\nMetric | Count\n--- | ---:\n")
        for k,v in summary.items(): f.write(f"{k} | {v}\n")
        f.write("\nFile | Cue | OCR exact | Pack hit | Expected Turkish\n--- | ---: | --- | --- | ---\n")
        for r in details: f.write("{file} | {cue} | {ocr_exact} | {pack_hit} | {target_exact}\n".format(**r))
    assert len(groups)==12 and len(details)==36 and summary["pack_hit"]>0

if __name__=="__main__":
    run(Path(sys.argv[1]).resolve())
