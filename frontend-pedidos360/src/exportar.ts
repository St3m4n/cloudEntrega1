// Descarga de datos en CSV pensado para Excel en español (Chile):
// separador ";" y coma decimal, con BOM para que respete tildes y eñes.

export type Celda = string | number;

function celdaCsv(valor: Celda): string {
  const texto = typeof valor === 'number'
    ? (Number.isInteger(valor) ? String(valor) : valor.toFixed(1).replace('.', ','))
    : valor;
  return /[;"\r\n]/.test(texto) ? `"${texto.replace(/"/g, '""')}"` : texto;
}

export function descargarCsv(nombreArchivo: string, filas: Celda[][]): void {
  const contenido = '﻿' + filas.map(fila => fila.map(celdaCsv).join(';')).join('\r\n');
  const url = URL.createObjectURL(new Blob([contenido], { type: 'text/csv;charset=utf-8' }));
  const enlace = document.createElement('a');
  enlace.href = url;
  enlace.download = nombreArchivo;
  document.body.appendChild(enlace);
  enlace.click();
  enlace.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
