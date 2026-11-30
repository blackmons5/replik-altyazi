"""Use repeated dialogue as bilingual evidence, scoped to the current cue."""
import math
import re
from collections import Counter, defaultdict


def sentences(text):
    return [p.strip() for p in re.split(r'(?<=[!?.])\s+(?=[^\W\d_]|["“])', text.strip()) if p.strip()]


def words(text):
    return re.findall(r"[^\W_]+", text.casefold())


def key(text):
    return " ".join(words(text))


class DialogueReview:
    def __init__(self, rows, answers):
        self.answers = answers
        self.rows = rows
        self.variants = defaultdict(lambda: defaultdict(list))
        self.freq = Counter()
        self.capitals = Counter()
        self.lower = Counter()
        self.index = {(r["file"], r["scene"], int(r["cue"])): i for i, r in enumerate(rows)}
        for en in answers:
            self.freq.update(set(words(en)))
            for token in re.findall(r"[^\W\d_]+", en):
                if token.islower():
                    self.lower[token.casefold()] += 1
            for match in re.finditer(r"(?<=\s)([A-Z][a-z]{2,})\b", en):
                self.capitals[match[1].lower()] += 1
        for i, row in enumerate(rows):
            en = row["text_en"]
            tr, flags = answers[en]
            left, right = sentences(en), sentences(tr)
            if len(left) != len(right) or any(f in flags for f in ("unchanged", "check_completeness", "check_numbers")):
                continue
            for a, b in zip(left, right):
                if key(a) and key(b):
                    self.variants[key(a)][b].append(i)
        self.names = {n for n, count in self.capitals.items() if count >= 3 and count > 8*self.lower[n]}

    def neighbor(self, i, offset):
        r = self.rows[i]
        j = self.index.get((r["file"], r["scene"], int(r["cue"])+offset))
        return self.rows[j]["text_en"] if j is not None else ""

    def context(self, i, phrase):
        return set(words(" ".join((self.neighbor(i,-1), self.rows[i]["text_en"], self.neighbor(i,1))))) - set(phrase.split())

    def choose(self, phrase, i):
        variants = self.variants.get(phrase, {})
        # Ignore punctuation-only alternatives and the current occurrence as evidence.
        choices = {}
        for tr, refs in variants.items():
            if len(refs) == 1 and refs[0] == i:
                continue
            choices.setdefault(key(tr), []).append((tr, refs))
        if len(choices) == 1:
            return max(next(iter(choices.values())), key=lambda item: len(item[1]))[0], False
        if not choices:
            return None, False
        # Common phrases have too many interchangeable forms for a reliable choice.
        if sum(len(refs) for group in choices.values() for _, refs in group) > 80:
            return None, True
        ctx = self.context(i, phrase)
        ranked = []
        for group in choices.values():
            best = (0, "")
            for tr, refs in group:
                for j in refs:
                    if j == i:
                        continue
                    shared = ctx & self.context(j, phrase)
                    rare = [w for w in shared if self.freq[w] < len(self.answers)*0.01]
                    if len(rare) >= 2:
                        score = sum(math.log(len(self.answers)/max(1,self.freq[w])) for w in rare)
                        best = max(best, (score, tr))
            ranked.append(best)
        ranked.sort(reverse=True)
        if ranked[0][0] >= ranked[1][0] + 5:
            return ranked[0][1], True
        return None, True

    def check(self, i):
        en = self.rows[i]["text_en"]
        tr, existing = self.answers[en]
        flags = {f for f in existing.split("|") if f in {"unchanged","sentence_alignment","check_completeness","check_numbers"}}
        parts, draft = sentences(en), sentences(tr)
        if len(parts) > len(draft):
            candidates = [self.choose(key(p), i)[0] for p in parts]
            if all(candidates):
                tr = " ".join(candidates)
                flags.add("rebuilt_from_aligned_dialogue")
            flags.add("sentence_alignment")
        elif len(parts) == len(draft):
            for k, p in enumerate(parts):
                candidate, ambiguous = self.choose(key(p), i)
                if ambiguous:
                    flags.add("check_context")
                    if candidate and key(candidate) != key(draft[k]):
                        draft[k] = candidate
                        flags.add("context_candidate_applied")
            if "context_candidate_applied" in flags:
                tr = " ".join(draft)
        if en.count("?") > tr.count("?"):
            flags.add("check_question")
        if self.names.intersection(words(en)).difference(words(tr)):
            flags.add("check_name")
        if Counter(re.findall(r"\d+", en)) != Counter(re.findall(r"\d+", tr)):
            flags.add("check_numbers")
        return tr, "|".join(sorted(flags))
