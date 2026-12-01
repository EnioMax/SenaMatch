// Leitura e máscara de dezenas, compartilhadas pelas rotas /api/lotes e /api/conferir.

export const MAX_DEZENAS = 6;

export function lerDezenas(texto) {
  const partes = texto.split(',').map((p) => p.trim());
  if (partes.length > MAX_DEZENAS || partes.some((p) => !/^\d{1,2}$/.test(p))) return null;
  const dezenas = [...new Set(partes.map(Number))];
  return dezenas.every((d) => d >= 1 && d <= 60) ? dezenas.sort((a, b) => a - b) : null;
}

// mascara_bits tem 60 bits (dezena d liga o bit d - 1), mais que os 53 bits exatos de um Number.
export function mascaraDeDezenas(dezenas) {
  return dezenas.reduce((m, d) => m | (1n << BigInt(d - 1)), 0n);
}
