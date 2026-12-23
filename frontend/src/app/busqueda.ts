export function normalizarTermino(texto: string): string {
  return texto.trim().toLowerCase();
}

function compactar(texto: string): string {
  return texto.toLowerCase().replace(/[\s-]+/g, "");
}

export function coincideTexto(valor: string | null | undefined, termino: string): boolean {
  if (!termino) return true;
  return Boolean(valor) && String(valor).toLowerCase().includes(termino);
}

export function coincideCodigo(valor: string | null | undefined, termino: string): boolean {
  if (!termino) return true;
  if (!valor) return false;
  const texto = String(valor);
  if (texto.toLowerCase().includes(termino)) return true;
  const terminoCompacto = compactar(termino);
  return terminoCompacto.length > 0 && compactar(texto).includes(terminoCompacto);
}

export function terminosMultiples(texto: string): string[] {
  return texto
    .split(/[\s,;]+/)
    .map(normalizarTermino)
    .filter(Boolean);
}

export function coincideNumero(valor: number, termino: string): boolean {
  const limpio = termino.replace(/^#/, "").replace(/^0+(?=\d)/, "");
  return limpio.length > 0 && /^\d+$/.test(limpio) && String(valor).includes(limpio);
}

type Valor = string | null | undefined;

export interface CamposBusqueda {
  codigos?: Valor[];
  textos?: Valor[];
  numeros?: number[];
}

export function coincideBusqueda(texto: string, { codigos = [], textos = [], numeros = [] }: CamposBusqueda): boolean {
  const termino = normalizarTermino(texto);
  if (!termino) return true;
  if (
    textos.some((t) => coincideTexto(t, termino)) ||
    codigos.some((c) => coincideCodigo(c, termino)) ||
    numeros.some((n) => coincideNumero(n, termino))
  ) {
    return true;
  }
  const terminos = terminosMultiples(texto);
  return (
    terminos.length > 1 &&
    terminos.some((t) => codigos.some((c) => coincideCodigo(c, t)) || numeros.some((n) => coincideNumero(n, t)))
  );
}
