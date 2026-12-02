"""Replay all mapped dialogue in source order through the installed lookup code."""
import argparse
from collections import Counter
import csv
import io
import json
from pathlib import Path
import sys
import zipfile

def main(runtime, source, report):
    sys.path.insert(0,str(runtime.resolve()))
    from translate import GamePack
    from script_index import ScriptIndex
    pack = GamePack(runtime)
    index = ScriptIndex(runtime/"dialogue.sqlite3")
    totals = Counter()
    scenes = set()
    files = set()
    current = None
    with zipfile.ZipFile(source) as archive:
        name, = [s for s in archive.namelist() if Path(s).name == "map.csv"]
        with archive.open(name) as stream:
            for i,r in enumerate(csv.DictReader(io.TextIOWrapper(stream,encoding="utf-8-sig",newline=""))):
                scene = (r["file"],r["scene"])
                files.add(r["file"])
                scenes.add(scene)
                if current != scene:
                    index.position = None
                    current = scene
                raw = " ".join(r["text_en"].split())
                cue = r["file"]+"/"+r["cue"]
                expected = pack.variants.get(cue,pack.literal[raw])
                resolved = index.resolve(raw,i*0.5)
                matched_cue = index.cue_key if index.matched else None
                actual = pack.lookup(resolved,cue=matched_cue)
                if actual and index.matched and index.speaker_prefix and matched_cue in pack.variants:
                    actual = index.speaker_prefix + actual
                totals["cues"] += 1
                totals["shown"] += bool(actual)
                totals["matching_cue_translation"] += actual == expected
                if actual != expected:
                    totals["ambiguous_or_different_selection"] += 1
    counts = dict(files=len(files),file_scene_pairs=len(scenes),**totals)
    assert counts["cues"]==152679 and counts["shown"]==counts["cues"],counts
    assert totals["matching_cue_translation"] >= 152609, counts
    print(counts)
    if report:
        report.write_text(json.dumps(counts),encoding="utf8")

if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("runtime",type=Path)
    parser.add_argument("archive",type=Path)
    parser.add_argument("--report",type=Path)
    args = parser.parse_args()
    main(args.runtime,args.archive,args.report)
