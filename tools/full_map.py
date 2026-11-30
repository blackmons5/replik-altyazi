"""Build the Turkish draft and flag lines for human review."""
import csv
import gzip
import io
import json
import re
import random
import sys
import subprocess
import time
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
    first_row = {}
    for i, row in enumerate(rows):
        first_row.setdefault(row["text_en"], i)
    def git(*args, check=True):
        return subprocess.run(["git", *args], check=check)
    for start in range(part*5000, min(len(rows),(part+1)*5000),500):
        path = out / f"block-{start:06d}.json.gz"
        group = [r["text_en"] for i,r in enumerate(rows[start:start+500],start) if first_row[r["text_en"]]==i]
        if path.exists():
            with gzip.open(path, "rt", encoding="utf8") as f:
                assert set(json.load(f)) == set(group)
            continue
        answers = {}
        for en in group:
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
        with gzip.open(path, "wt", encoding="utf8") as f:
            json.dump(answers,f,ensure_ascii=False)
        git("add","--",str(path))
        git("commit","-m",f"Checkpoint source rows {start+1} to {min(start+500,len(rows))}")
        for attempt in range(20):
            git("pull","--rebase","origin","translation/full-map-opus")
            if git("push","origin","HEAD:translation/full-map-opus",check=False).returncode==0:
                break
            time.sleep(2+attempt)
        else:
            raise RuntimeError("Could not upload checkpoint")
else:
    answers = {}
    for start in range(0,len(rows),500):
        with gzip.open(out / f"block-{start:06d}.json.gz","rt",encoding="utf8") as f:
            block=json.load(f)
        assert not answers.keys() & block.keys()
        answers.update(block)
    assert set(answers) == set(texts)
    overrides = {
        ("gta_007.srt", "2381"): ("DISCOBWR_STRUGGLE_1_BANTER", "I'm just charging what other buildings in the area charge!", "Ben de çevredeki diğer binalarda ne kadar kira alınıyorsa o kadar alıyorum!"),
        ("gta_008.srt", "6432"): ("IE_FRWYC_V1_AGR_JACK_DRV", "The fuck you think you're doing? Get off me!", "Ne bok yediğini sanıyorsun? Bırak beni!"),
    }
    final = {}
    def checked(row):
        en = row["text_en"]
        identity = (row["file"], row["cue"])
        if identity in overrides:
            scene, source, target = overrides[identity]
            assert (scene, source) == (row["scene"], en)
            return target, ""
        tr, existing = answers[en]
        flags = list(filter(None, existing.split("|")))
        if en.count("?") > tr.count("?"):
            flags.append("check_question")
        for name in ("Jason", "Lucia", "Vice City", "Leonida"):
            if re.search(r"\b"+name+r"\b", en, re.I) and not re.search(r"\b"+name+r"\b", tr, re.I):
                flags.append("check_name"); break
        if re.search(r"\bGet off me[!.?]", en, re.I) and not re.search(r"bırak|üstümden|çekil|uzak dur|dokunma", tr, re.I):
            flags.append("check_command")
        return tr, "|".join(flags)
    inspected = [checked(r) for r in rows]
    clean = [i for i, (tr, flag) in enumerate(inspected) if not flag and (rows[i]["file"], rows[i]["cue"]) not in overrides]
    sample = set(random.Random(20261130).sample(clean, 50))
    flagged = 0
    with gzip.open(out/"gta6-tr.csv.gz","wt",encoding="utf-8-sig",newline="") as full, gzip.open(out/"review.csv.gz","wt",encoding="utf-8-sig",newline="") as review:
        fields = [*rows[0], "text_tr", "review"]
        writer = csv.DictWriter(full, fields)
        reviewer = csv.DictWriter(review, fields + ["previous_en","next_en"])
        writer.writeheader()
        reviewer.writeheader()
        for i, row in enumerate(rows):
            tr, flag = inspected[i]
            final[row["file"],row["cue"]] = tr
            assert tr.strip()
            record = dict(row,text_tr=tr,review=flag)
            writer.writerow(record)
            if flag or i in sample:
                flagged += int(bool(flag))
                def adjacent(j):
                    return rows[j]["text_en"] if 0 <= j < len(rows) and rows[j]["scene"] == row["scene"] else ""
                reviewer.writerow(dict(record, review=flag or "unflagged_sample", previous_en=adjacent(i-1), next_en=adjacent(i+1)))
    with gzip.open(out/"gta6-tr.csv.gz","rt",encoding="utf-8-sig",newline="") as full:
        for original, translated in zip(rows,csv.DictReader(full),strict=True):
            assert translated["text_tr"] and all(translated[k] == v for k,v in original.items())
    (out/"report.json").write_text(json.dumps(dict(rows=len(rows),unique=len(texts),review=flagged,unflagged_sample=len(sample),cue_overrides=len(overrides))),encoding="utf-8")

    by_cue = {(r["file"],r["cue"]):r for r in rows}
    verified = set()
    with zipfile.ZipFile("dialogue-source.zip") as src, zipfile.ZipFile(out/"gta6-tr-srt.zip","w",zipfile.ZIP_DEFLATED) as result:
        for original in src.namelist():
            if not original.lower().endswith(".srt"): continue
            filename = Path(original).name
            converted = []
            for block in re.split(r"\n[ \t]*\n",src.read(original).decode("utf-8-sig").replace("\r","").strip()):
                number,timing,english=block.split("\n",2)
                identity=(filename,number)
                row=by_cue[identity]
                assert identity not in verified and timing.split(" --> ")[0]==row["start"]
                assert english.split()==row["text_en"].split()
                verified.add(identity)
                converted.append(number+"\n"+timing+"\n"+final[identity])
            result.writestr(filename,"\n\n".join(converted)+"\n")
    assert verified == set(by_cue)
