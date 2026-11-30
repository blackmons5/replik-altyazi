"""Translate a reproducible 1,000-cue sample from the AccelSubs dialogue map."""
import csv
import io
import json
import sys
import tempfile
import time
import zipfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "local"))
from script_index import build
from translate import Opus


def main():
    archive = ROOT / "dialogue-source.zip"
    with tempfile.TemporaryDirectory() as tmp:
        build(archive, Path(tmp) / "dialogue.sqlite3")  # Verify file, cue, start and English against the SRTs.
    with zipfile.ZipFile(archive) as packed:
        entry, = [name for name in packed.namelist() if Path(name).name == "map.csv"]
        with packed.open(entry) as data:
            rows = list(csv.DictReader(io.TextIOWrapper(data, encoding="utf-8-sig", newline="")))
    if len(rows) < 1000:
        raise ValueError("The map contains fewer than 1,000 cues")

    # Ten 100-cue passages, evenly spread from the beginning to the end.
    starts = [i * (len(rows) - 100) // 9 for i in range(10)]
    sample = [row for start in starts for row in rows[start:start + 100]]
    model = Opus()
    started = time.perf_counter()
    drafts = {}
    counts = Counter()
    output = ROOT / "trial-output"
    output.mkdir(exist_ok=True)
    path = output / "map-1000-tr.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=[*sample[0], "text_tr", "review"])
        writer.writeheader()
        for row in sample:
            english = row["text_en"]
            if english not in drafts:
                drafts[english] = model.translate(english)
            turkish = drafts[english]
            if not turkish.strip():
                raise ValueError(f"Empty result at {row['file']}/{row['cue']}")
            flag = ("placeholder" if model.placeholder.search(turkish) else
                    "unchanged" if turkish.casefold().strip() == english.casefold().strip() else "")
            counts[flag] += 1
            writer.writerow(dict(row, text_tr=turkish, review=flag))
    seconds = time.perf_counter() - started
    with path.open(encoding="utf-8-sig", newline="") as stream:
        checked = list(csv.DictReader(stream))
    if len(checked) != 1000 or len({(r["file"], r["cue"]) for r in checked}) != 1000:
        raise ValueError("Expected 1,000 distinct source cues")
    for original, result in zip(sample, checked, strict=True):
        if any(result[key] != value for key, value in original.items()) or not result["text_tr"].strip():
            raise ValueError("CSV round-trip verification failed")
    report = dict(rows=len(checked), unique_english=len(drafts), source_rows=len(rows),
                  unique_english_in_map=len({r["text_en"] for r in rows}),
                  seconds=round(seconds, 2), unchanged=counts["unchanged"], placeholders=counts["placeholder"],
                  scenes=len({r["scene"] for r in sample if r["scene"]}), starts_1_based=[s+1 for s in starts])
    (output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("TRIAL_RESULT " + json.dumps(report))
    for i in (0,1,2,100,101,200,201,400,500,600,700,800,900,999):
        print("TRIAL_EXAMPLE " + json.dumps([checked[i]["text_en"], checked[i]["text_tr"]], ensure_ascii=False))


if __name__ == "__main__":
    main()
