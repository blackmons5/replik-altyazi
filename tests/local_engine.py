import importlib.util
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from statistics import median
from time import perf_counter
from types import SimpleNamespace

base = Path(sys.argv[1]).resolve()
spec = importlib.util.spec_from_file_location("translate", base / "translate.py")
engine = importlib.util.module_from_spec(spec)
spec.loader.exec_module(engine)
model = engine.Opus()
lines = ["Thank you very much.", "Open the door."]
results = [model.translate(line) for line in lines]
assert "teşekkür" in results[0].casefold(), results
assert "kap" in results[1].casefold(), results
print("Bundled CPU translation passed:", ascii(results))

samples = [
    "Did you see what happened?",
    "We should wait here until the shop closes.",
    "I left the keys on the table, but you can take my car.",
    "Keep going straight. I'll call you when I get there.",
]
durations = []
for sample in samples:
    start = perf_counter()
    translated = model.translate(sample)
    durations.append((perf_counter() - start) * 1000)
    assert translated and not model.placeholder.search(translated), (sample, translated)
print("Warm local dialogue translation median ms:", round(median(durations)))

class ScriptedDecoder:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.beams = []

    def translate_batch(self, inputs, *, beam_size, **options):
        self.beams.append(beam_size)
        return [SimpleNamespace(hypotheses=[[next(self.responses)]])]

probe = engine.Opus.__new__(engine.Opus)
probe.source = SimpleNamespace(encode=lambda text, **options: text.split())
probe.target = SimpleNamespace(decode=lambda tokens: tokens[0])
probe.engine = ScriptedDecoder(["⁇ Dikkat et.", "Arkadan gelen araca dikkat et."])
assert probe.translate("Watch out for the car behind you.") == "Arkadan gelen araca dikkat et."
assert probe.engine.beams == [1, 2]
probe.engine = ScriptedDecoder(["Gel.", "Kapıyı kilitle ve dışarıda beni bekle."])
assert probe.translate("Lock the front door and wait for me right outside.") == "Kapıyı kilitle ve dışarıda beni bekle."
assert probe.engine.beams == [1, 2]
probe.engine = ScriptedDecoder(["Dur!"])
assert probe.translate("Stop!") == "Dur!"
assert probe.engine.beams == [1]

def request(text):
    return json.dumps({"line": base64.b64encode(text.encode()).decode(), "local": True, "pack": False})

with subprocess.Popen([sys.executable, "-B", "-u", str(base / "translate.py")],
                      stdin=subprocess.PIPE, stdout=subprocess.PIPE) as worker:
    requests = "\n".join([request(lines[0]), request(lines[1]), ""]).encode("utf-8-sig")
    replies, _ = worker.communicate(requests, timeout=90)
    first, second = map(json.loads, replies.splitlines())
    assert worker.returncode == 0 and "teşekkür" in first["text"].casefold() and "kap" in second["text"].casefold(), replies
with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    second = engine.GamePack(base)
    assert len(second.literal) > 120000
    source, expected = next(iter(second.literal.items()))
    assert second.lookup(source) == expected
    bundled_request = request(source)
    bundled_request = dict(json.loads(bundled_request), pack=True, local=False)
    reply = subprocess.run([sys.executable, "-B", str(base / "translate.py")],
                           input=json.dumps(bundled_request).encode(), stdout=subprocess.PIPE,
                           env={**os.environ, "LOCALAPPDATA": str(folder)}, check=True)
    assert json.loads(reply.stdout)["text"] == expected
    second.literal = {}
    second.tables = ({engine.key("Open the door!"): "Kapıyı aç!"}, {})
    assert second.lookup("Lucia: OPEN the door.") == "Lucia: Kapıyı aç!"
    assert second.lookup("A different sentence.") is None
    source = "Keep to the middle of the road."
    sentence = "Stay here."
    entries = {engine.key(source): "Yolun ortasından git.", engine.key(sentence): "Burada kal."}
    second.tables = (entries, {})
    assert second.lookup("Keep to the middie of the road.") == "Yolun ortasından git."
    assert second.lookup("Do not keep to the middle of the road.") is None
    assert second.lookup("Keep to the middie of the raad.") is None
    ambiguous = engine.key("Keep to the mlddie of the road.")
    entries[ambiguous] = "Başka bir çeviri."
    assert second.lookup("Keep to the middie of the road.") is None
    del entries[ambiguous]
    requests = []
    def live(missing):
        requests.append(missing)
        return "Işığı kapat."
    assert second.lookup("Stay here. Turn off the light.", live) == "Burada kal. Işığı kapat."
    assert requests == ["Turn off the light."]
    requests.clear()
    assert second.lookup(source, live) == "Yolun ortasından git." and not requests

    print("Bundled pack, OCR correction and fallback verified.")
