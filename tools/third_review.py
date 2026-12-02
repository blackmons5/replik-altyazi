"""Reassess outstanding cues with bilingual similarity and constrained OPUS alternatives."""
import gzip
import json
import re
import sys
from pathlib import Path

import retry_dialogue as prior
from dialogue_review import sentences, words

# Complete utterances whose Turkish can be improved without guessing a scene.
edited = {
    "C'mere!": "Gel buraya!",
    "Payday!": "Ödeme günü!",
    "Well... that's one way to tenderise it.": "Şey... onu yumuşatmanın bir yolu da bu.",
    "Hey, you don't see them cops? Get 'em off our ass.": "Hey, polisleri görmüyor musun? Şunları peşimizden at!",
    "Just...Keep it together. Don't let it be for nothing. Get us out of here.": "Sadece... kendini toparla. Her şey boşa gitmesin. Bizi buradan çıkar.",
    "You got this! You got this!": "Yapabilirsin! Yapabilirsin!",
}

def review_rows():
    rows = []
    for row in prior.read("second-pass/comparison.csv.gz"):
        if row["remaining"]:
            row["text_tr"] = row.pop("selected_tr")
            row["review"] = row.pop("remaining")
            row["previous_candidate"] = row.pop("alternative_tr")
            rows.append(row)
    assert len(rows) == 41239
    return rows

def process(rows, part):
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer
    sys.path.insert(0, str(Path("local").resolve()))
    from translate import Opus
    model = Opus()
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 3
    enc = ort.InferenceSession("qa/model.onnx", sess_options=opts, providers=["CPUExecutionProvider"])
    tok = Tokenizer.from_file("qa/tokenizer.json")
    tok.enable_truncation(max_length=128)
    tok.enable_padding(pad_id=1, pad_token="<pad>")
    names = {x.name for x in enc.get_inputs()}
    subset = rows[part::16]
    results = []
    for start in range(0,len(subset),32):
        batch = subset[start:start+32]
        phrases = list(dict.fromkeys(r["text_en"] for r in batch))
        inp = [model.source.encode(p,out_type=str)+["</s>"] for p in phrases]
        outputs = model.engine.translate_batch(inp, beam_size=5, num_hypotheses=4, max_batch_size=16,
                                               replace_unknowns=True, max_decoding_length=192)
        candidates = {p:[model.target.decode(h).strip() for h in out.hypotheses] for p,out in zip(phrases,outputs,strict=True)}
        unique = {s for r in batch for s in (r["text_en"], r["text_tr"],r["previous_candidate"],r["previous_en"],r["next_en"],*candidates[r["text_en"]]) if s}
        ordered = sorted(unique,key=len)
        vec = {}
        for n in range(0,len(ordered),24):
            group = ordered[n:n+24]
            tokens = tok.encode_batch(group)
            arrays = {k:np.asarray([getattr(t,a) for t in tokens],dtype=np.int64) for k,a in
                      [("input_ids","ids"),("attention_mask","attention_mask"),("token_type_ids","type_ids")]}
            hidden = enc.run(None,{k:v for k,v in arrays.items() if k in names})[0]
            pooled = (hidden*arrays["attention_mask"][:,:,None]).sum(axis=1)
            norm = pooled / np.maximum(1e-9,np.linalg.norm(pooled,axis=1,keepdims=True))
            vec.update(zip(group,norm))
        for r in batch:
            en,old = r["text_en"],r["text_tr"]
            flags = set(r["review"].split("|"))
            before = prior.defects(r,old)
            context = [vec[r[k]] for k in ("previous_en","next_en") if r[k]]
            def score(tr):
                main = float(vec[en] @ vec[tr])
                return main + (0.05*sum(float(v @ vec[tr]) for v in context)/len(context) if context else 0)
            protected = {w.casefold() for w in re.findall(r"(?<=\s)[A-Z][a-z]{2,}",en)} & set(words(old))
            safe = [tr for tr in [old,r["previous_candidate"],*candidates[en]] if tr and
                    prior.defects(r,tr)<=before and protected.issubset(words(tr))]
            best = max(safe,key=score)
            tr = old
            if en in edited:
                tr = edited[en]
                flags = prior.defects(r,tr)
            elif "context_candidate_applied" not in flags and best != old and score(best)>score(old)+0.085 and float(vec[en] @ vec[best])>=0.68:
                tr = best
            if en not in edited:
                flags -= before - prior.defects(r,tr)
                # A context ambiguity found by the corpus is still open even when similarity is high.
            results.append([r["file"],r["cue"],tr,"|".join(sorted(flags)),best])
    with gzip.open(f"retry-{part}.json.gz","wt",encoding="utf8") as f:
        json.dump(results,f,ensure_ascii=False)

if __name__ == "__main__":
    rows = review_rows()
    if sys.argv[1]=="assemble":
        prior.out = Path("translations/second-pass")
        prior.dest = Path("translations/third-pass")
        prior.assemble(rows)
    else:
        process(rows,int(sys.argv[1]))
