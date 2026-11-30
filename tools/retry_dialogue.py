"""Second pass on first-pass review cues only."""
import csv
import gzip
import json
import re
import sys
import zipfile
from collections import Counter
from pathlib import Path
from dialogue_review import sentences, words

out = Path("translations")
dest = out / "second-pass"


def read(name):
    with gzip.open(out / name, "rt", encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def defects(row, tr):
    en = row["text_en"]
    problems = set()
    if len(sentences(en)) > len(sentences(tr)):
        problems.add("sentence_alignment")
    if tr.count("?") < en.count("?"):
        problems.add("check_question")
    if Counter(re.findall(r"\d+", en)) != Counter(re.findall(r"\d+", tr)):
        problems.add("check_numbers")
    if words(en) == words(tr):
        problems.add("unchanged")
    if not words(tr) or re.search(r"<unk>|\ufffd|\u2047", tr) or len(words(en)) >= 6 and 3*len(words(tr)) < len(words(en)):
        problems.add("check_completeness")
    return problems


def retry(rows, part):
    sys.path.insert(0, str(Path("local").resolve()))
    from translate import Opus
    model = Opus()
    subset = rows[part::16]
    results = []
    for n in range(0,len(subset),32):
        group = subset[n:n+32]
        phrases = sorted({p for r in group for p in [r["text_en"], *sentences(r["text_en"])]})
        tokens = [model.source.encode(p, out_type=str)+["</s>"] for p in phrases]
        output = model.engine.translate_batch(tokens, beam_size=4, num_hypotheses=3,
                    replace_unknowns=True, max_decoding_length=256, max_batch_size=16)
        choices = {p:[model.target.decode(h).strip() for h in o.hypotheses] for p,o in zip(phrases,output,strict=True)}
        for r in group:
            en, old = r["text_en"], r["text_tr"]
            flags = set(r["review"].split("|"))
            before = defects(r,old)
            candidates = list(choices[en])
            parts = sentences(en)
            if len(parts)>1:
                candidates.append(" ".join(choices[p][0] for p in parts))
            selected, issues = old, before
            for tr in candidates:
                current = defects(r,tr)
                # Require a demonstrable improvement and preserve existing scene choices and name evidence.
                if current < issues and not flags.intersection({"context_candidate_applied","check_name"}) and tr.strip():
                    selected, issues = tr, current
            remaining = flags.difference({"sentence_alignment","check_completeness","unchanged","check_question","check_numbers"}) | issues
            results.append([r["file"],r["cue"],selected,"|".join(sorted(remaining)),candidates[0]])
    with gzip.open(f"retry-{part}.json.gz","wt",encoding="utf8") as stream:
        json.dump(results,stream,ensure_ascii=False)


def assemble(review):
    dest.mkdir(exist_ok=True)
    allrows = read("gta6-tr.csv.gz")
    key = lambda r:(r["file"],r["cue"])
    updates = {}
    for part in range(16):
        with gzip.open(f"retry-{part}.json.gz","rt",encoding="utf8") as stream:
            for file,cue,tr,flags,alt in json.load(stream):
                assert (file,cue) not in updates and tr.strip()
                updates[file,cue] = tr,flags,alt
    assert set(updates) == {key(r) for r in review}
    changed = unresolved = 0
    with gzip.open(dest/"comparison.csv.gz","wt",encoding="utf-8-sig",newline="") as stream:
        writer = csv.DictWriter(stream,[*review[0],"alternative_tr","selected_tr","remaining"])
        writer.writeheader()
        for r in review:
            tr,flags,alt = updates[key(r)]
            changed += tr != r["text_tr"]
            unresolved += bool(flags)
            writer.writerow(dict(r,alternative_tr=alt,selected_tr=tr,remaining=flags))
    with gzip.open(dest/"gta6-tr.csv.gz","wt",encoding="utf-8-sig",newline="") as stream:
        writer=csv.DictWriter(stream,allrows[0])
        writer.writeheader()
        for r in allrows:
            if key(r) in updates:
                r["text_tr"],r["review"],_ = updates[key(r)]
            writer.writerow(r)
    seen=set()
    with zipfile.ZipFile(out/"gta6-tr-srt.zip") as source, zipfile.ZipFile(dest/"gta6-tr-srt.zip","w",zipfile.ZIP_DEFLATED) as target:
        for name in source.namelist():
            blocks=source.read(name).decode("utf8").rstrip("\n").split("\n\n")
            for i,block in enumerate(blocks):
                cue,timing,tr=block.split("\n",2)
                k=(Path(name).name,cue)
                if k in updates:
                    assert k not in seen
                    seen.add(k)
                    blocks[i]="\n".join((cue,timing,updates[k][0]))
            target.writestr(name,"\n\n".join(blocks)+"\n")
    assert seen==set(updates)
    report=dict(retried=len(review),changed=changed,remaining=unresolved)
    (dest/"report.json").write_text(json.dumps(report))
    print(report)


if __name__ == "__main__":
    flagged=[r for r in read("review.csv.gz") if r["review"]!="unflagged_sample"]
    if sys.argv[1]=="assemble":
        assemble(flagged)
    else:
        retry(flagged,int(sys.argv[1]))
