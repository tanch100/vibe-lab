"""Which skill would an agent pick for this request? A BM25 ranking over name + description."""
import math
import re

from .checks import keywords


def rank(skills, prompt, top=5):
    docs = []
    for sk in skills:
        text = " ".join([sk.name.replace("-", " "), sk.description, sk.when_to_use])
        words = []
        for w in re.findall(r"[a-z0-9][a-z0-9+#.-]*", text.lower()):
            words.extend(keywords(w))
        if sk.name:
            words.extend(sorted(keywords(sk.name.replace("-", " "))) * 2)  # names are strong signals
        docs.append((sk, words))
    q = keywords(prompt)
    if not q or not docs:
        return []
    n = len(docs)
    avg = sum(len(d) for _, d in docs) / n or 1
    df = {t: sum(1 for _, d in docs if t in d) for t in q}
    results = []
    for sk, words in docs:
        s, hits = 0.0, []
        for t in q:
            tf = words.count(t)
            if not tf:
                continue
            idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
            s += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * len(words) / avg))
            hits.append(t)
        if s > 0:
            results.append((round(s, 2), sk, sorted(hits)))
    results.sort(key=lambda r: (-r[0], r[1].name))
    return results[:top]
