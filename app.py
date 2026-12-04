"""Rovelle v3 · Backend (Flask + SQLite) · ISO-310 Diseño Web · UNAPEC · Grupo 5

Uso:  python app.py init   (crea la base de datos, el catálogo demo y el admin)
      python app.py        (inicia el servidor en http://127.0.0.1:5000)
"""
import os, re, sys, time, secrets, sqlite3, smtplib, threading
from email.message import EmailMessage
from flask import Flask, g, request, jsonify, session
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

try:
    from dotenv import load_dotenv; load_dotenv()
except ImportError:
    pass

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.environ.get('DATABASE', os.path.join(BASE, 'rovelle.db'))
UPLOADS = os.path.join(BASE, 'static', 'uploads')
IVA = 0.18
ESTADOS = ['Pendiente', 'Pagado', 'En preparación', 'Enviado', 'Entregado', 'Cancelado']
PAGOS = ('Tarjeta', 'Transferencia', 'Contra entrega')
EMAIL = re.compile(r'^\S+@\S+\.\S+$')
STRIPE_KEY = os.environ.get('STRIPE_SECRET_KEY')
BASE_URL = os.environ.get('BASE_URL', 'http://127.0.0.1:5000').rstrip('/')
CURRENCY = os.environ.get('CURRENCY', 'dop')
ICONOS = {'Vestidos': 'dress', 'Blusas': 'top', 'Pantalones': 'pants'}

app = Flask(__name__, static_folder='static', static_url_path='')
app.config.update(
    SECRET_KEY=os.environ.get('SECRET_KEY') or secrets.token_hex(32),
    SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax',
    SESSION_COOKIE_SECURE=os.environ.get('COOKIE_SECURE') == '1',
    MAX_CONTENT_LENGTH=3 * 1024 * 1024)

SCHEMA = """
CREATE TABLE IF NOT EXISTS categoria(
  id_categoria INTEGER PRIMARY KEY AUTOINCREMENT, nombre TEXT NOT NULL UNIQUE, descripcion TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS cliente(
  id_cliente INTEGER PRIMARY KEY AUTOINCREMENT, nombre TEXT NOT NULL, correo TEXT NOT NULL UNIQUE,
  direccion TEXT DEFAULT '', password_hash TEXT NOT NULL,
  rol TEXT NOT NULL DEFAULT 'cliente' CHECK(rol IN ('cliente','inventario','admin')),
  activo INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS producto(
  id_producto INTEGER PRIMARY KEY AUTOINCREMENT,
  id_categoria INTEGER NOT NULL REFERENCES categoria(id_categoria),
  nombre TEXT NOT NULL, descripcion TEXT DEFAULT '', precio REAL NOT NULL CHECK(precio>=0),
  color TEXT DEFAULT '', color_hex TEXT DEFAULT '#B0345C', imagen TEXT DEFAULT '',
  activo INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS producto_stock(
  id_stock INTEGER PRIMARY KEY AUTOINCREMENT, id_producto INTEGER NOT NULL REFERENCES producto(id_producto),
  talla TEXT NOT NULL, stock INTEGER NOT NULL DEFAULT 0 CHECK(stock>=0), UNIQUE(id_producto, talla));
CREATE TABLE IF NOT EXISTS pedido(
  id_pedido INTEGER PRIMARY KEY AUTOINCREMENT, num TEXT UNIQUE,
  id_cliente INTEGER NOT NULL REFERENCES cliente(id_cliente),
  fecha TEXT NOT NULL DEFAULT (datetime('now','localtime')), total REAL NOT NULL, estado TEXT NOT NULL DEFAULT 'Pendiente',
  nombre_entrega TEXT, telefono TEXT, direccion_entrega TEXT);
CREATE TABLE IF NOT EXISTS detalle_pedido(
  id_detalle INTEGER PRIMARY KEY AUTOINCREMENT, id_pedido INTEGER NOT NULL REFERENCES pedido(id_pedido),
  id_producto INTEGER NOT NULL REFERENCES producto(id_producto), talla TEXT NOT NULL,
  cantidad INTEGER NOT NULL CHECK(cantidad>0), precio REAL NOT NULL);
CREATE TABLE IF NOT EXISTS pago(
  id_pago INTEGER PRIMARY KEY AUTOINCREMENT, id_pedido INTEGER NOT NULL REFERENCES pedido(id_pedido),
  metodo_pago TEXT NOT NULL, fecha TEXT NOT NULL DEFAULT (datetime('now','localtime')),
  monto REAL NOT NULL, estado TEXT NOT NULL DEFAULT 'Pendiente', referencia TEXT);
"""

# ---------- utilidades ----------
class Err(Exception):
    def __init__(self, m, c=400): self.m, self.c = m, c

@app.errorhandler(Err)
def _err(e): return jsonify(error=e.m), e.c

@app.errorhandler(413)
def _big(e): return jsonify(error='El archivo es demasiado grande (máx. 3 MB).'), 413

def db():
    if 'db' not in g:
        g.db = sqlite3.connect(DB); g.db.row_factory = sqlite3.Row
        g.db.execute('PRAGMA foreign_keys=ON')
    return g.db

@app.teardown_appcontext
def _close(e):
    d = g.pop('db', None)
    if d: d.close()

@app.before_request
def _csrf():
    # Defensa CSRF: las peticiones que modifican datos deben traer esta cabecera (un formulario externo no puede enviarla).
    if request.path.startswith('/api/') and request.method != 'GET' and request.headers.get('X-Requested-With') != 'fetch':
        raise Err('Solicitud no válida.')

@app.after_request
def _headers(r):
    r.headers['X-Content-Type-Options'] = 'nosniff'
    r.headers['X-Frame-Options'] = 'DENY'
    r.headers['Referrer-Policy'] = 'same-origin'
    if request.path.startswith('/api/'): r.headers['Cache-Control'] = 'no-store'
    return r

def me():
    uid = session.get('uid')
    if not uid: return None
    return db().execute('SELECT * FROM cliente WHERE id_cliente=? AND activo=1', (uid,)).fetchone()

def need(*roles):
    u = me()
    if not u: raise Err('Inicia sesión para continuar.', 401)
    if roles and u['rol'] not in roles: raise Err('No tienes permiso para esta acción.', 403)
    return u

def pub(u): return {'name': u['nombre'], 'email': u['correo'], 'rol': u['rol']} if u else None

FAILS = {}
def throttle(key):
    now = time.time(); FAILS[key] = [t for t in FAILS.get(key, []) if now - t < 600]
    if len(FAILS[key]) >= 5: raise Err('Demasiados intentos. Espera unos minutos.', 429)

def send_mail(to, subject, body):
    host = os.environ.get('SMTP_HOST')
    if not host:
        app.logger.info('[correo no configurado] %s -> %s', subject, to); return
    def run():
        try:
            m = EmailMessage(); m['To'] = to; m['Subject'] = subject
            m['From'] = os.environ.get('SMTP_FROM') or os.environ.get('SMTP_USER', 'rovelle@localhost')
            m.set_content(body)
            with smtplib.SMTP(host, int(os.environ.get('SMTP_PORT', '587')), timeout=15) as s:
                s.starttls()
                if os.environ.get('SMTP_USER'): s.login(os.environ['SMTP_USER'], os.environ.get('SMTP_PASSWORD', ''))
                s.send_message(m)
        except Exception as e:
            app.logger.error('Error enviando correo: %s', e)
    threading.Thread(target=run, daemon=True).start()

# ---------- catálogo ----------
def products(todos=False):
    c = db()
    rows = c.execute('SELECT p.*, c.nombre categoria FROM producto p JOIN categoria c USING(id_categoria)'
                     + ('' if todos else ' WHERE p.activo=1') + ' ORDER BY p.id_producto').fetchall()
    st = {}
    for s in c.execute('SELECT * FROM producto_stock ORDER BY id_stock'):
        st.setdefault(s['id_producto'], {})[s['talla']] = s['stock']
    return [{'id': r['id_producto'], 'n': r['nombre'], 'c': r['categoria'], 'id_categoria': r['id_categoria'],
             'p': r['precio'], 'cn': r['color'], 'col': r['color_hex'], 'd': r['descripcion'], 'img': r['imagen'],
             'activo': r['activo'], 'i': ICONOS.get(r['categoria'], 'top'), 's': st.get(r['id_producto'], {})} for r in rows]

@app.get('/api/products')
def api_products(): return jsonify(products())

# ---------- cuentas ----------
@app.post('/api/register')
def register():
    d = request.get_json(silent=True) or {}
    nom = (d.get('name') or '').strip()[:80]; mail = (d.get('email') or '').strip().lower(); pw = d.get('password') or ''
    if not nom: raise Err('Escribe tu nombre.')
    if not EMAIL.match(mail): raise Err('Escribe un correo válido.')
    if len(pw) < 8: raise Err('La contraseña debe tener al menos 8 caracteres.')
    try:
        cur = db().execute('INSERT INTO cliente(nombre,correo,password_hash) VALUES(?,?,?)', (nom, mail, generate_password_hash(pw)))
        db().commit()
    except sqlite3.IntegrityError:
        raise Err('Ese correo ya tiene una cuenta. Inicia sesión.', 409)
    session.clear(); session['uid'] = cur.lastrowid
    return jsonify(user=pub(me()))

@app.post('/api/login')
def login():
    d = request.get_json(silent=True) or {}
    mail = (d.get('email') or '').strip().lower(); key = f'{request.remote_addr}|{mail}'
    throttle(key)
    u = db().execute('SELECT * FROM cliente WHERE correo=? AND activo=1', (mail,)).fetchone()
    if not u or not check_password_hash(u['password_hash'], d.get('password') or ''):
        FAILS.setdefault(key, []).append(time.time())
        raise Err('Correo o contraseña incorrectos.', 401)
    session.clear(); session['uid'] = u['id_cliente']
    return jsonify(user=pub(u))

@app.post('/api/logout')
def logout(): session.clear(); return jsonify(ok=True)

@app.get('/api/me')
def api_me(): return jsonify(user=pub(me()))

# ---------- pedidos ----------
def order_json(pid, admin=False):
    c = db()
    o = c.execute('SELECT o.*, cl.correo, cl.nombre cliente FROM pedido o JOIN cliente cl USING(id_cliente) WHERE id_pedido=?', (pid,)).fetchone()
    items = c.execute('SELECT d.id_producto id, d.talla t, d.cantidad q, d.precio p, pr.nombre n FROM detalle_pedido d '
                      'JOIN producto pr USING(id_producto) WHERE id_pedido=?', (pid,)).fetchall()
    pg = c.execute('SELECT * FROM pago WHERE id_pedido=?', (pid,)).fetchone()
    r = {'num': o['num'], 'fecha': o['fecha'][:10], 'estado': o['estado'], 'total': o['total'],
         'pago': pg['metodo_pago'], 'pago_estado': pg['estado'], 'items': [dict(i) for i in items]}
    if admin:
        r.update(cliente=o['cliente'], email=o['correo'], telefono=o['telefono'], direccion=f"{o['direccion_entrega']}", entrega=o['nombre_entrega'])
    return r

def own_order(num, u):
    o = db().execute('SELECT * FROM pedido WHERE num=? AND id_cliente=?', (num, u['id_cliente'])).fetchone()
    if not o: raise Err('Pedido no encontrado.', 404)
    return o

def restore_stock(pid):
    c = db()
    for d in c.execute('SELECT * FROM detalle_pedido WHERE id_pedido=?', (pid,)).fetchall():
        c.execute('UPDATE producto_stock SET stock=stock+? WHERE id_producto=? AND talla=?', (d['cantidad'], d['id_producto'], d['talla']))

def notify(pid):
    o = order_json(pid, True)
    lineas = '\n'.join(f"  {i['q']} x {i['n']} (talla {i['t']})" for i in o['items'])
    send_mail(o['email'], f"Rovelle · Pedido {o['num']}: {o['estado']}",
              f"Hola {o['cliente']},\n\nTu pedido {o['num']} está en estado: {o['estado']}.\n\n{lineas}\n\nTotal: RD${o['total']:,.2f}\nPago: {o['pago']}\n\nGracias por comprar en Rovelle.")

def mark_paid(o):
    c = db()
    c.execute("UPDATE pago SET estado='Pagado' WHERE id_pedido=?", (o['id_pedido'],))
    c.execute("UPDATE pedido SET estado='Pagado' WHERE id_pedido=? AND estado='Pendiente'", (o['id_pedido'],))
    c.commit(); notify(o['id_pedido'])

def stripe_paid(pg):
    if not (STRIPE_KEY and pg and pg['referencia']): return False
    import stripe; stripe.api_key = STRIPE_KEY
    return stripe.checkout.Session.retrieve(pg['referencia']).payment_status == 'paid'

@app.post('/api/orders')
def create_order():
    u = need(); d = request.get_json(silent=True) or {}
    items = d.get('items') or []; pago = d.get('pago')
    nom, tel, ciu, dire = [(d.get(k) or '').strip()[:150] for k in ('nombre', 'telefono', 'ciudad', 'direccion')]
    if pago not in PAGOS: raise Err('Método de pago no válido.')
    if not items or not nom or not ciu or not dire or not re.match(r'^[\d\s()+-]{7,20}$', tel): raise Err('Completa los datos de entrega.')
    c = db(); lines = []; sub = 0
    try:
        c.execute('BEGIN IMMEDIATE')
        for it in items:
            try: pid, q, t = int(it['id']), int(it['q']), str(it['t'])
            except (KeyError, ValueError, TypeError): raise Err('Carrito no válido.')
            if not 1 <= q <= 20: raise Err('Cantidad no válida.')
            p = c.execute('SELECT * FROM producto WHERE id_producto=? AND activo=1', (pid,)).fetchone()
            if not p: raise Err('Un producto de tu carrito ya no está disponible.', 409)
            r = c.execute('UPDATE producto_stock SET stock=stock-? WHERE id_producto=? AND talla=? AND stock>=?', (q, pid, t, q))
            if r.rowcount != 1: raise Err(f'No hay suficiente stock de {p["nombre"]} (talla {t}).', 409)
            lines.append((pid, t, q, p['precio'], p['nombre'])); sub += p['precio'] * q
        total = round(sub * (1 + IVA), 2)
        cur = c.execute('INSERT INTO pedido(id_cliente,total,nombre_entrega,telefono,direccion_entrega) VALUES(?,?,?,?,?)',
                        (u['id_cliente'], total, nom, tel, f'{dire}, {ciu}'))
        pid_ = cur.lastrowid; num = 'RV-%05d' % pid_
        c.execute('UPDATE pedido SET num=? WHERE id_pedido=?', (num, pid_))
        c.executemany('INSERT INTO detalle_pedido(id_pedido,id_producto,talla,cantidad,precio) VALUES(?,?,?,?,?)',
                      [(pid_, a, b, q, p) for a, b, q, p, _ in lines])
        c.execute('INSERT INTO pago(id_pedido,metodo_pago,monto) VALUES(?,?,?)', (pid_, pago, total))
        c.commit()
    except BaseException:
        c.rollback(); raise
    out = {'order': order_json(pid_)}
    if pago == 'Tarjeta' and STRIPE_KEY:
        try:
            import stripe; stripe.api_key = STRIPE_KEY
            li = [{'price_data': {'currency': CURRENCY, 'product_data': {'name': f'{n} (talla {t})'}, 'unit_amount': int(round(p * 100))}, 'quantity': q}
                  for _, t, q, p, n in lines]
            li.append({'price_data': {'currency': CURRENCY, 'product_data': {'name': 'ITBIS (18 %)'}, 'unit_amount': int(round(sub * IVA * 100))}, 'quantity': 1})
            s = stripe.checkout.Session.create(mode='payment', line_items=li, client_reference_id=num, customer_email=u['correo'],
                                               success_url=f'{BASE_URL}/?pago=ok&pedido={num}', cancel_url=f'{BASE_URL}/?pago=cancelado&pedido={num}')
            c.execute('UPDATE pago SET referencia=? WHERE id_pedido=?', (s.id, pid_)); c.commit()
            out['checkout_url'] = s.url
        except Exception as e:
            app.logger.error('Stripe: %s', e)
            c.execute("UPDATE pedido SET estado='Cancelado' WHERE id_pedido=?", (pid_,)); restore_stock(pid_); c.commit()
            raise Err('No se pudo iniciar el pago con tarjeta. Intenta de nuevo o elige otro método.', 502)
    notify(pid_)
    return jsonify(out)

@app.get('/api/orders')
def my_orders():
    u = need()
    ids = db().execute('SELECT id_pedido FROM pedido WHERE id_cliente=? ORDER BY id_pedido DESC', (u['id_cliente'],)).fetchall()
    return jsonify([order_json(i['id_pedido']) for i in ids])

@app.get('/api/orders/<num>/sync')
def sync_order(num):
    o = own_order(num, need())
    pg = db().execute('SELECT * FROM pago WHERE id_pedido=?', (o['id_pedido'],)).fetchone()
    if pg['estado'] != 'Pagado' and stripe_paid(pg): mark_paid(o)
    return jsonify(order=order_json(o['id_pedido']))

@app.post('/api/orders/<num>/cancel')
def cancel_mine(num):
    o = own_order(num, need()); c = db()
    pg = c.execute('SELECT * FROM pago WHERE id_pedido=?', (o['id_pedido'],)).fetchone()
    if stripe_paid(pg): mark_paid(o); raise Err('Este pedido ya fue pagado. Contacta a la tienda para cancelarlo.', 409)
    if o['estado'] != 'Pendiente': raise Err('Solo puedes cancelar pedidos pendientes. Contacta a la tienda.', 409)
    c.execute("UPDATE pedido SET estado='Cancelado' WHERE id_pedido=?", (o['id_pedido'],)); restore_stock(o['id_pedido']); c.commit()
    notify(o['id_pedido'])
    return jsonify(ok=True)

# ---------- administración ----------
@app.get('/api/admin/orders')
def admin_orders():
    need('admin', 'inventario')
    ids = db().execute('SELECT id_pedido FROM pedido ORDER BY id_pedido DESC').fetchall()
    return jsonify([order_json(i['id_pedido'], True) for i in ids])

@app.post('/api/admin/orders/<num>/estado')
def admin_estado(num):
    u = need('admin', 'inventario'); est = (request.get_json(silent=True) or {}).get('estado')
    if est not in ESTADOS: raise Err('Estado no válido.')
    if u['rol'] == 'inventario' and est != 'En preparación': raise Err('Inventario solo puede marcar "En preparación".', 403)
    c = db(); o = c.execute('SELECT * FROM pedido WHERE num=?', (num,)).fetchone()
    if not o: raise Err('Pedido no encontrado.', 404)
    if o['estado'] == est: return jsonify(ok=True)
    if o['estado'] in ('Entregado', 'Cancelado'): raise Err('Este pedido ya está cerrado.', 409)
    if est == 'Cancelado':
        if o['estado'] == 'Enviado': raise Err('No se puede cancelar un pedido ya enviado.', 409)
        restore_stock(o['id_pedido'])
    if est == 'Pagado': c.execute("UPDATE pago SET estado='Pagado' WHERE id_pedido=?", (o['id_pedido'],))
    c.execute('UPDATE pedido SET estado=? WHERE id_pedido=?', (est, o['id_pedido'])); c.commit()
    notify(o['id_pedido'])
    return jsonify(ok=True)

@app.get('/api/admin/products')
def admin_products(): need('admin', 'inventario'); return jsonify(products(True))

@app.post('/api/admin/products')
def admin_save_product():
    need('admin'); f = request.form; c = db()
    nom = f.get('nombre', '').strip()[:100]; cat = f.get('categoria', '').strip()[:50]
    try: precio = float(f.get('precio', ''))
    except ValueError: raise Err('Precio no válido.')
    if not nom or not cat or precio < 0: raise Err('Completa nombre, categoría y precio.')
    hexc = f.get('color_hex', '#B0345C')
    if not re.match(r'^#[0-9a-fA-F]{6}$', hexc): hexc = '#B0345C'
    tallas = {}
    for part in f.get('tallas', '').split(','):
        if ':' in part:
            t, n = part.split(':', 1)
            if t.strip() and n.strip().isdigit(): tallas[t.strip().upper()[:4]] = int(n)
    img = None; file = request.files.get('imagen')
    if file and file.filename:
        ext = os.path.splitext(secure_filename(file.filename))[1].lower()
        if ext not in ('.png', '.jpg', '.jpeg', '.webp'): raise Err('La imagen debe ser PNG, JPG o WEBP.')
        os.makedirs(UPLOADS, exist_ok=True); name = secrets.token_hex(8) + ext
        file.save(os.path.join(UPLOADS, name)); img = '/uploads/' + name
    c.execute('INSERT OR IGNORE INTO categoria(nombre) VALUES(?)', (cat,))
    idc = c.execute('SELECT id_categoria FROM categoria WHERE nombre=?', (cat,)).fetchone()[0]
    activo = 1 if f.get('activo', '1') in ('1', 'true', 'on') else 0
    pid = f.get('id')
    if pid:
        if not c.execute('SELECT 1 FROM producto WHERE id_producto=?', (pid,)).fetchone(): raise Err('Producto no encontrado.', 404)
        c.execute('UPDATE producto SET id_categoria=?,nombre=?,descripcion=?,precio=?,color=?,color_hex=?,activo=? WHERE id_producto=?',
                  (idc, nom, f.get('descripcion', '')[:500], precio, f.get('color', '')[:30], hexc, activo, pid))
        if img: c.execute('UPDATE producto SET imagen=? WHERE id_producto=?', (img, pid))
    else:
        pid = c.execute('INSERT INTO producto(id_categoria,nombre,descripcion,precio,color,color_hex,imagen,activo) VALUES(?,?,?,?,?,?,?,?)',
                        (idc, nom, f.get('descripcion', '')[:500], precio, f.get('color', '')[:30], hexc, img or '', activo)).lastrowid
    for t, n in tallas.items():
        c.execute('INSERT INTO producto_stock(id_producto,talla,stock) VALUES(?,?,?) ON CONFLICT(id_producto,talla) DO UPDATE SET stock=excluded.stock', (pid, t, n))
    c.commit()
    return jsonify(ok=True, id=int(pid))

@app.post('/api/admin/stock')
def admin_stock():
    need('admin', 'inventario'); d = request.get_json(silent=True) or {}
    try: pid, n = int(d['id']), int(d['stock'])
    except (KeyError, ValueError, TypeError): raise Err('Datos no válidos.')
    if n < 0: raise Err('El stock no puede ser negativo.')
    r = db().execute('UPDATE producto_stock SET stock=? WHERE id_producto=? AND talla=?', (n, pid, str(d.get('t'))))
    db().commit()
    if r.rowcount != 1: raise Err('Talla no encontrada.', 404)
    return jsonify(ok=True)

@app.get('/api/admin/users')
def admin_users():
    need('admin')
    rows = db().execute('SELECT id_cliente id, nombre, correo, rol, activo FROM cliente ORDER BY id_cliente').fetchall()
    return jsonify([dict(r) for r in rows])

@app.post('/api/admin/users/<int:uid>')
def admin_user(uid):
    u = need('admin'); d = request.get_json(silent=True) or {}
    if uid == u['id_cliente']: raise Err('No puedes modificar tu propia cuenta.', 409)
    if 'rol' in d:
        if d['rol'] not in ('cliente', 'inventario', 'admin'): raise Err('Rol no válido.')
        db().execute('UPDATE cliente SET rol=? WHERE id_cliente=?', (d['rol'], uid))
    if 'activo' in d: db().execute('UPDATE cliente SET activo=? WHERE id_cliente=?', (1 if d['activo'] else 0, uid))
    db().commit()
    return jsonify(ok=True)

@app.get('/api/admin/report')
def admin_report():
    need('admin'); a = request.args.get('desde') or '0000-01-01'; b = (request.args.get('hasta') or '9999-12-31') + ' 23:59:59'
    c = db()
    t = c.execute("SELECT COUNT(*) n, COALESCE(SUM(total),0) s FROM pedido WHERE estado!='Cancelado' AND fecha BETWEEN ? AND ?", (a, b)).fetchone()
    top = c.execute("SELECT pr.nombre n, SUM(d.cantidad) q, SUM(d.cantidad*d.precio) s FROM detalle_pedido d JOIN pedido o USING(id_pedido) "
                    "JOIN producto pr USING(id_producto) WHERE o.estado!='Cancelado' AND o.fecha BETWEEN ? AND ? GROUP BY pr.id_producto ORDER BY q DESC LIMIT 5", (a, b)).fetchall()
    return jsonify(pedidos=t['n'], ventas=t['s'], top=[dict(r) for r in top])

@app.get('/')
def home(): return app.send_static_file('index.html')

@app.get('/admin')
def admin_page(): return app.send_static_file('admin.html')

# ---------- inicialización ----------
DEMO = [('Vestidos', 'Vestido Aurora', 2450, 'Rosa', '#B0345C', {'S': 4, 'M': 3, 'L': 2}, 'Vestido midi de caída suave, ideal para cenas y eventos.'),
        ('Blusas', 'Blusa Marfil', 1250, 'Lila', '#8E7AA8', {'S': 5, 'M': 5, 'L': 3, 'XL': 1}, 'Blusa ligera de manga corta, fácil de combinar.'),
        ('Pantalones', 'Pantalón Lino', 1890, 'Verde', '#5E8C7B', {'S': 3, 'M': 4, 'L': 4, 'XL': 2}, 'Pantalón de lino fresco, corte recto y cintura alta.'),
        ('Vestidos', 'Vestido Brisa', 2790, 'Rosa', '#D1788F', {'S': 0, 'M': 0, 'L': 0}, 'Vestido largo con vuelo.'),
        ('Blusas', 'Blusa Coral', 1390, 'Naranja', '#C9824F', {'S': 2, 'M': 6, 'L': 4}, 'Blusa de tela fluida con cuello en V.'),
        ('Pantalones', 'Pantalón Sastre', 2150, 'Azul', '#4A4E7A', {'S': 2, 'M': 3, 'L': 3, 'XL': 0}, 'Pantalón de corte sastre para oficina o salida formal.')]

def init():
    c = sqlite3.connect(DB); c.executescript(SCHEMA)
    if not c.execute('SELECT 1 FROM producto').fetchone():
        for cat, n, p, col, hx, tl, d in DEMO:
            c.execute('INSERT OR IGNORE INTO categoria(nombre) VALUES(?)', (cat,))
            idc = c.execute('SELECT id_categoria FROM categoria WHERE nombre=?', (cat,)).fetchone()[0]
            pid = c.execute('INSERT INTO producto(id_categoria,nombre,descripcion,precio,color,color_hex) VALUES(?,?,?,?,?,?)', (idc, n, d, p, col, hx)).lastrowid
            c.executemany('INSERT INTO producto_stock(id_producto,talla,stock) VALUES(?,?,?)', [(pid, t, s) for t, s in tl.items()])
        print('Catálogo demo creado.')
    mail, pw = os.environ.get('ADMIN_EMAIL', '').lower(), os.environ.get('ADMIN_PASSWORD', '')
    if mail and len(pw) >= 8:
        if c.execute('SELECT 1 FROM cliente WHERE correo=?', (mail,)).fetchone():
            print('El administrador ya existe.')
        else:
            c.execute("INSERT INTO cliente(nombre,correo,password_hash,rol) VALUES('Administrador',?,?,'admin')", (mail, generate_password_hash(pw)))
            print('Administrador creado:', mail)
    else:
        print('Define ADMIN_EMAIL y ADMIN_PASSWORD (mín. 8 caracteres) y ejecuta de nuevo para crear el administrador.')
    c.commit(); c.close()

if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'init':
        init()
    else:
        c = sqlite3.connect(DB); c.executescript(SCHEMA); c.close()
        if not os.environ.get('SECRET_KEY'): print('AVISO: define SECRET_KEY; las sesiones se cerrarán al reiniciar.')
        app.run(host=os.environ.get('HOST', '127.0.0.1'), port=int(os.environ.get('PORT', '5000')), debug=False)
