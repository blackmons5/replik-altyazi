import base64
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

runtime = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(runtime))
from script_index import ScriptIndex

db = runtime / "dialogue.sqlite3"
index = ScriptIndex(db)
assert index.db.execute("SELECT count(*) FROM cue").fetchone()[0] == 152679
assert index.resolve("When's the last time you played?", 0) == "When's the last time you played?"
assert index.position[:2] == ("ACBBL_FIRST_INSTANCE", 1)
assert index.next_line == "Oof. Uh, high school?"
assert index.resolve("Oof. Uh, high schooi?", 1) == "Oof. Uh, high school?"
assert index.position[:2] == ("ACBBL_FIRST_INSTANCE", 2)
assert index.resolve("Jason: You never toid me that.", 2) == "Jason: You never told me that."
assert index.next_line is None
assert index.resolve("FinaIly, about fuckin' time!", 15) == "Finally, about fuckin' time!"
assert index.next_line is None  # 3498 belongs to a different scene.
assert index.resolve("No sign of Halifox.", 20) == "No sign of Halifax."
for miss in ("G0!", "Don't sell the 40 boats.", "Completely invented diagnostic phrase."):
    assert index.resolve(miss, 21) == miss and not index.matched
assert ScriptIndex(db.with_name("absent.sqlite")).resolve("Keep playing.") == "Keep playing."

# Two scene-specific lines differ by one letter from the same OCR error.
fixture = sqlite3.connect(":memory:")
fixture.row_factory = sqlite3.Row
fixture.execute("CREATE TABLE cue(id INTEGER, scene TEXT, text TEXT, k TEXT, a TEXT, b TEXT)")
fixture.execute("CREATE TABLE vocabulary(word TEXT PRIMARY KEY)")
from script_index import edges, key
for i, scene, line in [(1, "A", "Follow the coastal road."), (2, "A", "Check the poster by the gate."),
                       (3, "B", "Check the porter by the gate.")]:
    k = key(line)
    fixture.execute("INSERT INTO cue VALUES(?,?,?,?,?,?)", (i, scene, line, k, *edges(k)))
ambiguous = ScriptIndex(db.with_name("absent.sqlite"))
ambiguous.db = fixture
raw = "Check the poxter by the gate."
assert ambiguous.resolve(raw, 0) == raw
ambiguous.resolve("Follow the coastal road.", 1)
assert ambiguous.resolve(raw, 2) == "Check the poster by the gate."
assert ambiguous.resolve(raw, 20) == raw

# Compare output and source provenance through the actual embedded translation process.
with TemporaryDirectory() as profile:
    def run(text, **options):
        request = {"line": base64.b64encode(text.encode()).decode(), "script": True, "pack": False, "local": True}
        request.update(options)
        result = subprocess.run([sys.executable, "-B", "-u", str(runtime / "translate.py")],
                                input=json.dumps(request).encode() + b"\n", stdout=subprocess.PIPE,
                                env={**os.environ, "LOCALAPPDATA": profile}, check=True, timeout=90)
        return json.loads(result.stdout)
    first = run("No sign of Halifox.")
    assert first["source"] == "No sign of Halifax." and first["text"] and first["provider"] == "OPUS-MT"
    with closing(sqlite3.connect(Path(profile) / "Replik/opus-en-tr-r1.sqlite3")) as cache:
        assert cache.execute("SELECT source,target FROM translations").fetchall() == [(first["source"], first["text"])]
        cache.execute("UPDATE translations SET target=?", ("Halifax görünmüyor.",))
        cache.commit()
    assert run("No sign of Halifax.")["text"] == "Halifax görünmüyor."
    for scope in ("local-r1", "gemini-test-model"):
        target = "Kaydedilmiş çeviri " + scope
        run(first["source"], scope=scope, save=base64.b64encode(target.encode()).decode())
        reopened = run("No sign of Halifox.", scope=scope)
        assert reopened["provider"] == "cache" and reopened["text"] == target
    assert run(first["source"], scope="gemini-new-model")["provider"] != "cache"
    with subprocess.Popen([sys.executable, "-B", "-u", str(runtime / "translate.py")],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          env={**os.environ, "LOCALAPPDATA": profile}) as worker:
        def ask(text, generation=1):
            payload = {"line": base64.b64encode(text.encode()).decode(), "local": True,
                       "script": True, "pack": False, "generation": generation}
            worker.stdin.write(json.dumps(payload).encode() + b"\n")
            worker.stdin.flush()
            return json.loads(worker.stdout.readline())
        first = "When's the last time you played?"
        second = "Oof. Uh, high school?"
        assert ask(first)["source"] == first
        confirmed = ask("Oof. Uh, high schooi?")
        assert confirmed["source"] == second and confirmed["provider"] == "OPUS-MT (prefetch)"
        # Changing session must drop the pending third line even when its text agrees.
        changed = ask("You never told me that.", generation=2)
        assert changed["source"] == "You never told me that." and changed["provider"] == "OPUS-MT"
        worker.stdin.close()
        assert worker.wait(timeout=30) == 0

samples = [r[0] for r in index.db.execute("SELECT text FROM cue WHERE id%601=0")]
times = []
for line in samples:
    start = perf_counter()
    index.resolve(line)
    times.append(1000 * (perf_counter() - start))
print(f"Verified SRT index, fallback, scene order and persistent MT cache. Exact lookup p95: {sorted(times)[int(.95*len(times))]:.2f} ms")
