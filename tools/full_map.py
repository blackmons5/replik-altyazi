"""Build the Turkish draft and flag lines for human review."""
import csv
import gzip
import io
import json
import re
import sys
import zipfile
from pathlib import Path

out = Path("translations")
out.mkdir(exist_ok=True)
with zipfile.ZipFile("dialogue-source.zip") as archive:
    name, = [s for s in archive.namelist() if Path(s).name == "map.csv"]
    with archive.open(name) as raw:
        rows = list(csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig", newline="")))
texts = sorted({row["text_en"] for row in rows})
assert len(rows) == 152679 and len(texts) == 125596
assert len({(r["file"], r["cue"]) for r in rows}) == len(rows)

def sentences(s):
    return [p for p in re.split(r"(?<=[.!?])\s+(?=[A-Z])", s.strip()) if p]

if sys.argv[1] != "assemble":
    sys.path.insert(0, str(Path("local").resolve()))
    from translate import Opus
    part = int(sys.argv[1])
    model = Opus()
    answers = {}
    for en in texts[part::8]:
        tr = model.translate(en)
        flags = []
        pieces = sentences(en)
        if len(pieces) > len(sentences(tr)):
            retry = [model.translate(p) for p in pieces]
            if all(p.strip() and not model.placeholder.search(p) for p in retry):
                tr = " ".join(retry)
            flags.append("sentence_alignment")
        if en.casefold().strip() == tr.casefold().strip():
            flags.append("unchanged")
        if model.placeholder.search(tr) or len(en.split()) >= 6 and len(tr.split()) < len(en.split()) / 3:
            flags.append("check_completeness")
        if re.findall(r"\d+", en) != re.findall(r"\d+", tr):
            flags.append("check_numbers")
        if re.search(r"\bcharg(?:e|es|ed|ing)\b", en, re.I):
            flags.append("check_charge_meaning")
        if not tr.strip():
            raise ValueError("Empty Turkish draft for " + repr(en))
        answers[en] = [tr, "|".join(flags)]
    with gzip.open(out / f"part-{part}.json.gz", "wt", encoding="utf-8") as f:
        json.dump(answers, f, ensure_ascii=False)
else:
    answers = {}
    for part in range(8):
        with gzip.open(out / f"part-{part}.json.gz", "rt", encoding="utf-8") as f:
            shard = json.load(f)
        assert set(shard) == set(texts[part::8])
        answers.update(shard)
    assert set(answers) == set(texts)
    flagged = 0
    with gzip.open(out/"gta6-tr.csv.gz","wt",encoding="utf-8-sig",newline="") as full, gzip.open(out/"review.csv.gz","wt",encoding="utf-8-sig",newline="") as review:
        fields = [*rows[0], "text_tr", "review"]
        writer = csv.DictWriter(full, fields)
        reviewer = csv.DictWriter(review, fields + ["previous_en","next_en"])
        writer.writeheader()
        reviewer.writeheader()
        for i, row in enumerate(rows):
            tr, flag = answers[row["text_en"]]
            assert tr.strip()
            record = dict(row,text_tr=tr,review=flag)
            writer.writerow(record)
            if flag:
                flagged += 1
                def adjacent(j):
                    return rows[j]["text_en"] if 0 <= j < len(rows) and rows[j]["scene"] == row["scene"] else ""
                reviewer.writerow(dict(record, previous_en=adjacent(i-1), next_en=adjacent(i+1)))
    with gzip.open(out/"gta6-tr.csv.gz","rt",encoding="utf-8-sig",newline="") as full:
        for original, translated in zip(rows,csv.DictReader(full),strict=True):
            assert translated["text_tr"] and all(translated[k] == v for k,v in original.items())
    (out/"report.json").write_text(json.dumps(dict(rows=len(rows),unique=len(texts),review=flagged)),encoding="utf-8")
