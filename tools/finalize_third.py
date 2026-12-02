"""Apply scene-reviewed translations to the third pass and rebuild its map and SRT."""
import csv
import gzip
import json
import os
import tempfile
from pathlib import Path

import retry_dialogue as prior
from third_review import review_rows, edited
from dialogue_review import words

def finalize():
    rows = review_rows()
    previous = prior.read("third-pass/comparison.csv.gz")
    assert len(rows) == len(previous)
    prior.out = Path("translations/second-pass").resolve()
    prior.dest = Path("translations/third-pass").resolve()
    notes = json.loads(Path(__file__).with_name("reviewed_cues.json").read_text(encoding="utf8"))
    accepted_pairs = {tuple(line.split("|")) for line in Path(__file__).with_name("reviewed_phrases.txt").read_text(encoding="utf8").splitlines() if line}
    accepted = 0
    applied = set()
    blocks = [[] for _ in range(16)]
    for i,(row,audit) in enumerate(zip(rows,previous,strict=True)):
        identifier = f'{row["file"]}/{row["cue"]}'
        assert all(row[k]==audit[k] for k in ("file","cue","text_en","text_tr"))
        tr,flags = audit["selected_tr"],audit["remaining"]
        # Short context-dependent reactions are poorly ranked by cosine similarity.
        # Preserve the old choice unless the candidate was explicitly edited.
        if len(words(row["text_en"])) <= 4 and row["text_en"] not in edited:
            tr,flags = row["text_tr"],row["review"]
        if identifier in notes:
            source,tr = notes[identifier]
            assert source==row["text_en"] and tr.strip()
            applied.add(identifier)
            flags=""
        elif (row["text_en"],tr) in accepted_pairs:
            flags = "|".join(f for f in flags.split("|") if f not in {"check_context","check_name","unchanged"})
            accepted += 1
        blocks[i%16].append([row["file"],row["cue"],tr,flags,audit["alternative_tr"]])
    assert applied == set(notes)
    cwd = Path.cwd()
    with tempfile.TemporaryDirectory() as tmp:
        try:
            os.chdir(tmp)
            for i,block in enumerate(blocks):
                with gzip.open(f"retry-{i}.json.gz","wt",encoding="utf8") as f:
                    json.dump(block,f,ensure_ascii=False)
            prior.assemble(rows)
        finally:
            os.chdir(cwd)
    report = prior.dest/"report.json"
    data = json.loads(report.read_text())
    data["scene_reviewed_cues"] = len(applied)
    data["reviewed_phrase_matches"] = accepted
    report.write_text(json.dumps(data))
    print(data)

if __name__ == "__main__":
    finalize()
