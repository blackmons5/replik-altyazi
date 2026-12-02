"""Build the AccelSubs runtime pack and verify the reviewed map, SRT and cue overrides."""
import argparse
from collections import Counter, defaultdict
import csv
import gzip
import io
import json
from pathlib import Path
import zipfile


def build(source, target):
    with gzip.open(source/"gta6-tr.csv.gz","rt",encoding="utf-8-sig",newline="") as f:
        rows = list(csv.DictReader(f))
    counts = defaultdict(Counter)
    by_cue = {}
    for row in rows:
        cue = row["file"] + "/" + row["cue"]
        assert cue not in by_cue and row["text_tr"].strip()
        by_cue[cue] = row
        en = " ".join(row["text_en"].split())
        counts[en][row["text_tr"]] += 1
    entries = {en:c.most_common(1)[0][0] for en,c in counts.items()}
    variants = {cue:r["text_tr"] for cue,r in by_cue.items() if entries[" ".join(r["text_en"].split())] != r["text_tr"]}
    seen = set()
    with zipfile.ZipFile(source/"gta6-tr-srt.zip") as archive:
        for filename in archive.namelist():
            blocks = archive.read(filename).decode("utf8").rstrip("\n").split("\n\n")
            for block in blocks:
                number,timing,text = block.split("\n",2)
                cue = filename+"/"+number
                r = by_cue[cue]
                assert cue not in seen and r["text_tr"] == text and timing.split(" --> ")[0]==r["start"]
                seen.add(cue)
    assert seen == by_cue.keys() and len(seen)==152679 and len(entries)==125596
    data = gzip.compress(json.dumps([entries,variants],ensure_ascii=False,separators=(",",":")).encode(),mtime=0)
    target.write_bytes(data)
    print("Verified",len(seen),"cues,",len(entries),"English lines,",len(variants),"cue-specific variants")


if __name__=="__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source",type=Path)
    cli.add_argument("target",type=Path)
    args = cli.parse_args()
    build(args.source,args.target)
