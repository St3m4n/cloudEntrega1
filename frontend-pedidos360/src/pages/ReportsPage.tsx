import { useEffect, useState } from 'react';
import { mensajeDe, useBff } from '../bff';
import { formatearPrecio } from '../catalogo';
import { descargarCsv } from '../exportar';
import type { Celda } from '../exportar';
import { BarrasHorizontales, Columnas } from '../components/graficos';
import type { Punto } from '../components/graficos';
import { OrderStatusBadge } from '../components/orders/OrderStatusBadge';
import { Icono } from '../components/Icono';
import { EncabezadoPagina, EstadoVacio, Kpi, Panel } from '../components/ui';
import { ESTADOS_PEDIDO } from '../pedidos';
import type { EstadoPedido } from '../tipos';

interface Kpis { sales: number; averageLeadTimeMinutes: number; activeOrders: number; deliveredOrders: number; salesByHour: Record<string, number>; states: Record<string, number>; leadTimes: { id: number; minutes: number }[]; updatedAt: string }
interface Top { productId: number; nombre: string; quantity: number }

function pesosCorto(valor: number): string {
  if (valor >= 1_000_000) return `$${(valor / 1_000_000).toLocaleString('es-CL', { maximumFractionDigits: 1 })} M`;
  if (valor >= 1_000) return `$${Math.round(valor / 1_000).toLocaleString('es-CL')} mil`;
  return `$${valor}`;
}
const minutos = (v: number) => `${v.toFixed(1)} min`;
const unidades = (v: number) => `${v} ${v === 1 ? 'unidad' : 'unidades'}`;
const pedidos = (v: number) => `${v} ${v === 1 ? 'pedido' : 'pedidos'}`;
const HORA = 3_600_000;

/** Una columna por hora de las últimas 24 h, con cero en las horas sin ventas para que el eje sea continuo. */
function ventasPorHora(ventas: Record<string, number>, ahora: number): Punto[] {
  const porHora = new Map<number, number>();
  for (const [h, v] of Object.entries(ventas)) porHora.set(Date.parse(h), (porHora.get(Date.parse(h)) ?? 0) + v);
  const puntos: Punto[] = [];
  for (let t = Math.floor((ahora - 24 * HORA) / HORA) * HORA; t <= ahora; t += HORA) {
    const fecha = new Date(t);
    puntos.push({
      etiqueta: fecha.toLocaleTimeString('es-CL', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }),
      detalle: fecha.toLocaleString('es-CL', { weekday: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }),
      valor: porHora.get(t) ?? 0,
    });
  }
  return puntos;
}

/** Una columna por día de los últimos 7 días (hora local). */
function ventasPorDia(ventas: Record<string, number>, ahora: number): Punto[] {
  const clave = (d: Date) => d.toDateString();
  const porDia = new Map<string, number>();
  for (const [h, v] of Object.entries(ventas)) { const k = clave(new Date(h)); porDia.set(k, (porDia.get(k) ?? 0) + v); }
  const puntos: Punto[] = [];
  const dia = new Date(ahora - 7 * 24 * HORA);
  dia.setHours(0, 0, 0, 0);
  for (; dia.getTime() <= ahora; dia.setDate(dia.getDate() + 1)) {
    puntos.push({
      etiqueta: dia.toLocaleDateString('es-CL', { weekday: 'short', day: 'numeric' }),
      detalle: dia.toLocaleDateString('es-CL', { weekday: 'long', day: 'numeric', month: 'long' }),
      valor: porDia.get(clave(dia)) ?? 0,
    });
  }
  return puntos;
}

const RANGOS_ENTREGA = [
  { etiqueta: '< 15 min', desde: 0, hasta: 15 },
  { etiqueta: '15–30', desde: 15, hasta: 30 },
  { etiqueta: '30–45', desde: 30, hasta: 45 },
  { etiqueta: '45–60', desde: 45, hasta: 60 },
  { etiqueta: '60–90', desde: 60, hasta: 90 },
  { etiqueta: '90+ min', desde: 90, hasta: Infinity },
];

const NOMBRE_RANGO: Record<string, string> = { last24h: 'Últimas 24 horas', last7d: 'Últimos 7 días' };

/** Mismo contenido que la pantalla, en secciones, para abrirlo en Excel. */
function filasReporte(kpis: Kpis, top: Top[], range: string, ventas: Punto[], tiempos: Punto[]): Celda[][] {
  const porHora = range === 'last24h';
  return [
    ['Reporte Pedidos360'],
    ['Rango', NOMBRE_RANGO[range]],
    ['Generado', new Date(kpis.updatedAt).toLocaleString('es-CL')],
    [],
    ['Indicador', 'Valor'],
    ['Ventas de pedidos entregados (CLP)', kpis.sales],
    ['Lead time promedio (minutos)', kpis.averageLeadTimeMinutes],
    ['Pedidos activos', kpis.activeOrders],
    ['Pedidos entregados', kpis.deliveredOrders],
    [],
    ['Pedidos por estado (todos los pedidos)'],
    ['Estado', 'Cantidad'],
    ...Object.entries(kpis.states).map(([e, n]) => [ESTADOS_PEDIDO.find(x => x.valor === e)?.etiqueta ?? e, n]),
    [],
    [porHora ? 'Ventas por hora' : 'Ventas por día'],
    [porHora ? 'Hora' : 'Día', 'Monto (CLP)'],
    ...ventas.map(v => [v.detalle ?? v.etiqueta, v.valor]),
    [],
    ['Productos más vendidos'],
    ['Producto', 'Unidades'],
    ...top.map(p => [p.nombre, p.quantity]),
    [],
    ['Tiempo hasta entrega'],
    ['Rango', 'Pedidos'],
    ...tiempos.map(t => [t.detalle ?? t.etiqueta, t.valor]),
    [],
    ['Detalle de entregas'],
    ['Pedido', 'Minutos hasta entrega'],
    // Con "#" Excel lo trata como texto y no redondea los 16 dígitos del id.
    ...kpis.leadTimes.map(l => [`#${l.id}`, l.minutes]),
  ];
}

function fechaArchivo(iso: string): string {
  const d = new Date(iso);
  const dos = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${dos(d.getMonth() + 1)}-${dos(d.getDate())}_${dos(d.getHours())}${dos(d.getMinutes())}`;
}

/** Distribución de pedidos entregados según los minutos que tardaron. */
function distribucionEntrega(tiempos: { minutes: number }[]): Punto[] {
  return RANGOS_ENTREGA.map(r => ({
    etiqueta: r.etiqueta,
    detalle: r.hasta === Infinity ? `${r.desde} minutos o más` : r.desde === 0 ? `Menos de ${r.hasta} minutos` : `Entre ${r.desde} y ${r.hasta} minutos`,
    valor: tiempos.filter(t => t.minutes >= r.desde && t.minutes < r.hasta).length,
  }));
}

export function ReportsPage() {
  const llamar = useBff(); const [range, setRange] = useState('last24h'); const [kpis, setKpis] = useState<Kpis | null>(null); const [top, setTop] = useState<Top[]>([]); const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    async function load() { try { const [k, t] = await Promise.all([llamar<Kpis>(`/api/report/kpis?range=${range}`), llamar<Top[]>(`/api/report/top-products?range=${range}`)]); if (active) { setKpis(k); setTop(t); setError(''); } } catch (e) { if (active) setError(mensajeDe(e)); } }
    void load(); const timer = window.setInterval(() => void load(), 10000); return () => { active = false; window.clearInterval(timer); };
  }, [llamar, range]);

  const ahora = kpis ? Date.parse(kpis.updatedAt) : 0;
  const hayVentas = Object.keys(kpis?.salesByHour ?? {}).length > 0;
  const ventas = !kpis ? [] : range === 'last24h' ? ventasPorHora(kpis.salesByHour, ahora) : ventasPorDia(kpis.salesByHour, ahora);
  const tiempos = distribucionEntrega(kpis?.leadTimes ?? []);

  function descargar() {
    if (!kpis) return;
    descargarCsv(`reporte-pedidos360-${range === 'last24h' ? '24h' : '7d'}-${fechaArchivo(kpis.updatedAt)}.csv`,
      filasReporte(kpis, top, range, ventas, tiempos));
  }
  const masVendidos = top.map(p => ({ etiqueta: p.nombre, valor: p.quantity }));
  const estados = Object.entries(kpis?.states ?? {}).filter(([, n]) => n > 0);

  return <>
    <EncabezadoPagina titulo="Reportes y KPIs" descripcion="Proyección alimentada por eventos de Kafka (orders.events). Se actualiza cada 10 segundos."
      acciones={<>
        <div className="pastillas" role="group" aria-label="Rango">
          <button className={`pastilla${range === 'last24h' ? ' activa' : ''}`} onClick={() => setRange('last24h')}>Últimas 24 horas</button>
          <button className={`pastilla${range === 'last7d' ? ' activa' : ''}`} onClick={() => setRange('last7d')}>Últimos 7 días</button>
        </div>
        <button className="boton secundario chico" onClick={descargar} disabled={!kpis} title="Descarga el reporte del rango elegido en CSV (se abre en Excel)">
          <Icono nombre="descargar" tamano={16} />Excel (CSV)
        </button>
        <button className="boton secundario chico" onClick={() => window.print()} disabled={!kpis} title="Abre la impresión; elige «Guardar como PDF» para descargarlo">
          <Icono nombre="imprimir" tamano={16} />PDF
        </button>
      </>} />
    {kpis && <p className="solo-impresion impresion-pie">
      Pedidos360 · {NOMBRE_RANGO[range]} · Generado el {new Date(kpis.updatedAt).toLocaleString('es-CL')}
    </p>}
    {error && <p role="alert" className="texto-error">{error}</p>}

    <div className="kpis">
      <Kpi icono="dinero" titulo="Ventas" valor={kpis ? formatearPrecio(kpis.sales) : '…'} nota="Pedidos entregados" />
      <Kpi icono="reloj" titulo="Lead time promedio" valor={kpis ? minutos(kpis.averageLeadTimeMinutes) : '…'} nota="Desde creación hasta entrega" />
      <Kpi icono="camion" titulo="Pedidos activos" valor={kpis?.activeOrders ?? '…'} nota="Aún no entregados ni cancelados" />
      <Kpi icono="check" titulo="Entregados" valor={kpis?.deliveredOrders ?? '…'} />
    </div>

    {estados.length > 0 && <Panel titulo="Pedidos por estado">
      <div className="estados-resumen">
        {estados.map(([e, n]) => ESTADOS_PEDIDO.some(x => x.valor === e)
          ? <span key={e} className="estados-resumen"><OrderStatusBadge estado={e as EstadoPedido} /> <strong>{n}</strong></span>
          : <span key={e} className="chip neutro">{e}: {n}</span>)}
      </div>
    </Panel>}

    <Panel titulo={range === 'last24h' ? 'Ventas por hora' : 'Ventas por día'}
      descripcion={range === 'last24h' ? 'Monto de pedidos entregados en cada hora de las últimas 24 horas.' : 'Monto de pedidos entregados cada día de la última semana.'}>
      {hayVentas ? <Columnas datos={ventas} formato={formatearPrecio} formatoEje={pesosCorto} columna={range === 'last24h' ? 'Hora' : 'Día'} />
        : <EstadoVacio titulo="Sin ventas en este rango" icono="reportes">Las ventas aparecen cuando un pedido se marca como entregado.</EstadoVacio>}
    </Panel>

    <div className="rejilla-2">
      <Panel titulo="Productos más vendidos" descripcion="Unidades en pedidos entregados.">
        {masVendidos.length ? <BarrasHorizontales datos={masVendidos} formato={unidades} columna="Producto" />
          : <EstadoVacio titulo="Sin ventas en este rango" icono="catalogo" />}
      </Panel>
      <Panel titulo="Tiempo hasta entrega" descripcion="Pedidos entregados según los minutos entre su creación y su entrega.">
        {kpis?.leadTimes.length ? <Columnas datos={tiempos} formato={pedidos} formatoEje={v => String(v)} columna="Minutos" />
          : <EstadoVacio titulo="Sin entregas en este rango" icono="reloj" />}
      </Panel>
    </div>
  </>;
}
