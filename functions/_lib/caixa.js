// Acesso à API pública da Caixa (Mega-Sena), compartilhado pelas rotas /api/sorteios e /api/conferir.

export const CAIXA = 'https://servicebus2.caixa.gov.br/portaldeloterias/api/megasena';

export function normalizar(d) {
  const dezenas = (d?.listaDezenas ?? []).map(Number).sort((a, b) => a - b);
  const numero = Number(d?.numero);
  if (!Number.isInteger(numero) || dezenas.length !== 6 || dezenas.some((n) => !(n >= 1 && n <= 60))) return null;
  const premios = {};
  for (const r of d.listaRateioPremio ?? []) {
    const acertos = { 1: 6, 2: 5, 3: 4 }[r.faixa];
    if (acertos) premios[acertos] = Number(r.valorPremio) || 0;
  }
  return { numero, data: String(d.dataApuracao ?? ''), dezenas, premios };
}

// concurso vazio/null = o mais recente. Lança erro (com .status) se a Caixa não responder 2xx.
export async function buscarConcurso(concurso, buscador = fetch) {
  const r = await buscador(concurso ? `${CAIXA}/${concurso}` : CAIXA, { headers: { Accept: 'application/json' } });
  if (!r.ok) throw Object.assign(new Error(`caixa ${r.status}`), { status: r.status });
  return normalizar(await r.json());
}
