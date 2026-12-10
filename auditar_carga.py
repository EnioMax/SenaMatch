import sqlite3, json, glob, hashlib
from collections import Counter

schema = open("schema.sql", encoding="utf-8").read()
tot = Counter(); padroes = Counter(); ex = []

for f in sorted(glob.glob("lotes_carga_*.sql")):
    con = sqlite3.connect(":memory:")
    con.executescript(schema)
    con.executescript(open(f, encoding="utf-8").read())
    for n, du, m, h, jg in con.execute(
        "SELECT numero, dezenas_unicas, mascara_bits, hash_sha256, jogos FROM lotes"):
        jogos = json.loads(jg)
        uni = sorted({d for j in jogos for d in j})
        esp = sum(1 << (d - 1) for d in uni)
        tot["lotes"] += 1
        if du != ",".join(f"{d:02d}" for d in uni):
            tot["uniao"] += 1
            if len(ex) < 20: ex.append((f, n, "uniao"))
        if int(m) != esp:
            tot["mascara"] += 1
            x = int(m) ^ esp
            sobra = tuple(d for d in range(1, 61) if (x >> (d-1)) & 1 and (int(m) >> (d-1)) & 1)
            falta = tuple(d for d in range(1, 61) if (x >> (d-1)) & 1 and (esp >> (d-1)) & 1)
            padroes[(sobra, falta)] += 1
            if len(ex) < 20: ex.append((f, n, "mascara"))
        h2 = hashlib.sha256(json.dumps(jogos, separators=(",", ":")).encode()).hexdigest()
        if h != h2:
            tot["hash"] += 1
            if len(ex) < 20: ex.append((f, n, "hash"))
    con.close()
    print(f, dict(tot), flush=True)

print("padrões de erro na máscara (sobra, falta):", padroes.most_common(10))
print("exemplos:", ex[:20])
