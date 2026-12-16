"""Historial demo para Pedidos360 (una semana de pedidos para que los reportes tengan datos).

Corre en ec2-apps con el venv que dejó init-db (trae oracledb) y lee las credenciales de
/opt/pedidos360/apps/.env, sin imprimirlas. Por ejemplo, desde una sesión de SSM en ec2-apps:

  sudo /opt/pedidos360/venv/bin/python seed_demo.py plan

  seed_demo.py plan      -> solo muestra qué se generaría
  seed_demo.py sembrar   -> inserta productos, pedidos y sus eventos en el outbox
  seed_demo.py limpiar   -> borra todo lo sembrado (pedidos, proyecciones, auditoría, productos)

En local (Oracle en Docker), indicar el .env local y la base publicada en el equipo:

  $env:P360_ENV='infra/local/.env'; $env:P360_DSN='localhost:1522/FREEPDB1'
  python scripts/seed_demo.py sembrar

Los pedidos se guardan en P360_ORDERS junto con sus eventos en el outbox. El publicador
real del servicio de pedidos los envía a Kafka (orders.events y audit.timeline) y los
@KafkaListener de reportes y auditoría los procesan como cualquier otro pedido.
No se generan mensajes RabbitMQ (correos, cocina, facturas) para el historial.
Todo lo sembrado lleva "demo": true (pedidos y productos) u origin "seed-demo" (eventos).
"""
import base64
import datetime as dt
import json
import os
import random
import sys
import uuid

import oracledb

MODO = sys.argv[1] if len(sys.argv) > 1 else 'plan'
ORIGEN = 'seed-demo'

env = {}
for linea in open(os.environ.get('P360_ENV', '/opt/pedidos360/apps/.env'), encoding='utf-8'):
    if '=' in linea:
        k, v = linea.rstrip('\n').split('=', 1)
        env[k] = v
DSN = os.environ.get('P360_DSN') or env['DB_URL'].split('@//', 1)[1]


def conectar(esquema):
    return oracledb.connect(user='P360_' + esquema, password=env.get(esquema + '_DB_PASSWORD') or env['DB_SCHEMA_PASSWORD'], dsn=DSN)


def leer(esquema, kind):
    with conectar(esquema) as c:
        cur = c.cursor()
        cur.execute('SELECT id, payload FROM p360_documents WHERE kind=:k', k=kind)
        return [(i, json.loads(p.read())) for i, p in cur]


def js(valor):
    return json.dumps(valor, ensure_ascii=False, separators=(',', ':'))


def instante(t):
    return t.strftime('%Y-%m-%dT%H:%M:%S.') + f'{t.microsecond // 1000:03d}Z'


def insertar(esquema, filas):
    with conectar(esquema) as c:
        cur = c.cursor()
        cur.setinputsizes(None, None, oracledb.DB_TYPE_CLOB)
        cur.executemany('INSERT INTO p360_documents (id, kind, payload, revision) VALUES (:1, :2, :3, 0)', filas)
        c.commit()


# --------------------------------------------------------------------------- limpiar
if MODO == 'limpiar':
    pedidos = [o['id'] for _, o in leer('ORDERS', 'order') if o.get('demo')]
    with conectar('ORDERS') as c:
        cur = c.cursor()
        cur.executemany('DELETE FROM p360_documents WHERE id=:1', [(f'order:{i}',) for i in pedidos])
        cur.execute("DELETE FROM p360_documents WHERE kind='outbox' AND DBMS_LOB.INSTR(payload, :m) > 0",
                    m=f'"origin":"{ORIGEN}"')
        print('outbox pendientes borrados:', cur.rowcount)
        c.commit()
    with conectar('REPORT') as c:
        cur = c.cursor()
        cur.executemany('DELETE FROM p360_documents WHERE id=:1', [(f'projection:{i}',) for i in pedidos])
        c.commit()
    with conectar('AUDIT') as c:
        cur = c.cursor()
        cur.execute("DELETE FROM p360_documents WHERE kind='audit' AND DBMS_LOB.INSTR(payload, :m) > 0",
                    m=f'"origin":"{ORIGEN}"')
        print('eventos de auditoría borrados:', cur.rowcount)
        c.commit()
    productos = [pid for pid, p in leer('CATALOG', 'product') if p.get('demo')]
    with conectar('CATALOG') as c:
        cur = c.cursor()
        cur.executemany('DELETE FROM p360_documents WHERE id=:1', [(pid,) for pid in productos])
        c.commit()
    print(f'pedidos borrados: {len(pedidos)}; productos borrados: {len(productos)}')
    sys.exit(0)

# --------------------------------------------------------------------------- catálogo
random.seed(20261125)
existentes = {p['nombre']: p for _, p in leer('CATALOG', 'product') if p.get('activo', True)}
if any(o.get('demo') for _, o in leer('ORDERS', 'order')):
    sys.exit('Ya hay pedidos demo sembrados; ejecuta "limpiar" antes de sembrar de nuevo.')

NUEVOS = [
    ('Teclado mecánico Redragon Kumara', 'Accesorios', 39990, 'Switches red, retroiluminación RGB, formato TKL', 85),
    ('Audífonos Sony WH-CH520', 'Audio', 44990, 'Inalámbricos Bluetooth, 50 horas de batería', 60),
    ('Webcam Logitech C920', 'Accesorios', 59990, 'Full HD 1080p con micrófono estéreo', 45),
    ('SSD Kingston NV2 1 TB', 'Almacenamiento', 54990, 'NVMe PCIe 4.0, hasta 3.500 MB/s', 70),
    ('Pendrive SanDisk Ultra 128 GB', 'Almacenamiento', 9990, 'USB 3.0, hasta 130 MB/s', 220),
    ('Tablet Samsung Galaxy Tab A9', 'Tablets', 169990, 'Pantalla de 8,7", 64 GB', 25),
    ('Router TP-Link Archer AX23', 'Redes', 49990, 'Wi-Fi 6 doble banda AX1800', 40),
]
filas_productos = []
for nombre, categoria, precio, descripcion, stock in NUEVOS:
    if nombre in existentes:
        continue
    pid = random.randrange(1_000_000_000_000_000, 9_000_000_000_000_000)
    p = {'id': pid, 'activo': True, 'nombre': nombre, 'descripcion': descripcion, 'categoria': categoria,
         'precio': precio, 'stock': stock, 'demo': True}
    existentes[nombre] = p
    filas_productos.append((f'product:{pid}', 'product', js(p)))

# Popularidad relativa: accesorios baratos se venden más que equipos caros.
POPULARIDAD = {
    'Mouse inalámbrico Logitech': 10, 'Pendrive SanDisk Ultra 128 GB': 9, 'Teclado mecánico Redragon Kumara': 7,
    'Audífonos Sony WH-CH520': 6, 'SSD Kingston NV2 1 TB': 5, 'Webcam Logitech C920': 4,
    'Monitor Samsung 24"': 4, 'Router TP-Link Archer AX23': 3, 'Notebook Lenovo IdeaPad': 2,
    'Tablet Samsung Galaxy Tab A9': 2,
}
catalogo = [p for p in existentes.values()]
pesos = [POPULARIDAD.get(p['nombre'], 3) for p in catalogo]

# --------------------------------------------------------------------------- clientes
def sujeto():
    return base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip('=')


NOMBRES = ['camila.rojas', 'matias.soto', 'valentina.munoz', 'benjamin.diaz', 'javiera.contreras', 'diego.silva',
           'fernanda.morales', 'sebastian.torres', 'catalina.herrera', 'tomas.fuentes', 'antonia.castro',
           'nicolas.vargas']
CLIENTES = [{'email': f'{n}@example.com', 'sub': sujeto()} for n in NOMBRES]
OPERADOR = sujeto()

# --------------------------------------------------------------------------- pedidos
ahora = dt.datetime.now(dt.timezone.utc)
inicio = ahora - dt.timedelta(days=7) + dt.timedelta(hours=1)
CHILE = dt.timezone(dt.timedelta(hours=-3))  # horario de verano (CLST)
HORAS = list(range(9, 22))
PESO_HORA = [3, 4, 5, 7, 8, 6, 4, 4, 5, 7, 8, 6, 3]  # peaks at lunch and after work

creaciones = []
hoy_local = ahora.astimezone(CHILE).date()
for atras in range(7, -1, -1):
    dia = hoy_local - dt.timedelta(days=atras)
    cantidad = 14 if atras == 1 else random.randint(7, 11)
    for _ in range(cantidad):
        hora = random.choices(HORAS, PESO_HORA)[0]
        t = dt.datetime(dia.year, dia.month, dia.day, hora, random.randrange(60), random.randrange(60),
                        random.randrange(1000) * 1000, tzinfo=CHILE).astimezone(dt.timezone.utc)
        if inicio <= t <= ahora - dt.timedelta(minutes=90):
            creaciones.append(t)
# Algunos pedidos recientes para que haya pedidos activos en distintos estados.
for minutos in (58, 41, 27, 14, 4):
    creaciones.append(ahora - dt.timedelta(minutes=minutos, seconds=random.randrange(60)))
creaciones.sort()

PASOS = [('ACEPTADO', 'OrderAccepted', (2, 9)), ('EN_PREPARACION', 'OrderPreparing', (3, 12)),
         ('DESPACHADO', 'OrderDispatched', (10, 28)), ('ENTREGADO', 'OrderDelivered', (12, 45))]

filas_pedidos, filas_outbox = [], []
resumen = {}
for creado in creaciones:
    cliente = random.choice(CLIENTES)
    oid = random.randrange(1_000_000_000_000_000, 9_000_000_000_000_000)
    elegidos = random.sample(range(len(catalogo)), 1) if random.random() < 0.45 else []
    while len(elegidos) < random.choice([1, 2, 2, 3]):
        i = random.choices(range(len(catalogo)), pesos)[0]
        if i not in elegidos:
            elegidos.append(i)
    items, total = [], 0
    for i in sorted(elegidos, key=lambda i: catalogo[i]['id']):
        p = catalogo[i]
        cantidad = random.choice([1, 1, 1, 2, 2, 3]) if p['precio'] < 60000 else 1
        items.append({'productId': p['id'], 'nombre': p['nombre'], 'quantity': cantidad, 'precio': p['precio']})
        total += p['precio'] * cantidad
    pedido = {'id': oid, 'cliente': cliente['email'], 'owner': cliente['sub'], 'email': cliente['email'],
              'estado': 'CREADO', 'creadoEn': instante(creado), 'version': 1, 'items': items, 'total': total}

    eventos = [('OrderCreated', creado, cliente['sub'], dict(pedido))]
    t = creado
    cancelar_en = random.choice([0, 1]) if random.random() < 0.06 and creado < ahora - dt.timedelta(hours=3) else None
    lento = random.random() < 0.12
    for n, (estado, tipo, (minimo, maximo)) in enumerate(PASOS):
        if cancelar_en == n:
            estado, tipo, (minimo, maximo) = 'CANCELADO', 'OrderCancelled', (4, 20)
        espera = random.uniform(minimo, maximo) + (random.uniform(25, 55) if lento and estado == 'ENTREGADO' else 0)
        siguiente = t + dt.timedelta(minutes=espera, seconds=random.randrange(60))
        if siguiente > ahora - dt.timedelta(seconds=30):
            break
        t = siguiente
        pedido = dict(pedido, estado=estado, version=pedido['version'] + 1, actualizadoEn=instante(t))
        if estado == 'ENTREGADO':
            pedido['entregadoEn'] = instante(t)
        actor = cliente['sub'] if estado == 'CANCELADO' and n == 0 else OPERADOR
        eventos.append((tipo, t, actor, dict(pedido)))
        if estado == 'CANCELADO':
            break

    resumen[pedido['estado']] = resumen.get(pedido['estado'], 0) + 1
    filas_pedidos.append((f'order:{oid}', 'order', js(dict(pedido, demo=True))))
    traza = str(uuid.uuid4())
    for tipo, momento, actor, foto in eventos:
        evento = {'type': tipo, 'eventId': str(uuid.uuid4()), 'timestamp': instante(momento), 'traceId': traza,
                  'correlationId': str(oid), 'actor': actor, 'origin': ORIGEN, 'order': foto}
        for destino in ('orders.events', 'audit.timeline'):
            entrada = {'destination': destino, 'id': str(uuid.uuid4()), 'attempts': 0,
                       'createdAt': instante(momento), 'message': evento}
            filas_outbox.append((f'outbox:{entrada["id"]}', 'outbox', js(entrada)))

ventas = sum(json.loads(f[2])['total'] for f in filas_pedidos if json.loads(f[2])['estado'] == 'ENTREGADO')
print(f'productos nuevos: {len(filas_productos)}; pedidos: {len(filas_pedidos)}; eventos en outbox: {len(filas_outbox)}')
print('por estado:', dict(sorted(resumen.items())), f'| ventas entregadas: ${ventas:,}'.replace(',', '.'))
print('desde', creaciones[0].astimezone(CHILE).isoformat(timespec='minutes'),
      'hasta', creaciones[-1].astimezone(CHILE).isoformat(timespec='minutes'))

if MODO == 'sembrar':
    if filas_productos:
        insertar('CATALOG', filas_productos)
    insertar('ORDERS', filas_pedidos + filas_outbox)
    print('Sembrado. El outbox del servicio de pedidos publicará los eventos en Kafka en los próximos segundos.')
