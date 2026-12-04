# Rovelle v3 — Tienda de ropa en línea

Proyecto de ISO-310 Diseño Web · UNAPEC · Grupo No. 5.
Backend en Python (Flask + SQLite) y frontend en HTML, CSS y JavaScript.

## Requisitos
- Python 3.10 o superior
- Un navegador actualizado

## Instalación
```bash
cd rovelle-v3
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # Windows: copy .env.example .env
```
Edita `.env`: define `SECRET_KEY`, `ADMIN_EMAIL` y `ADMIN_PASSWORD`.

## Ejecución
```bash
python app.py init     # crea la base de datos, el catálogo demo y el administrador
python app.py          # inicia el servidor
```
- Tienda: http://127.0.0.1:5000
- Administración: http://127.0.0.1:5000/admin (usa el correo y la clave del `.env`)

## Pagos con tarjeta (opcional)
1. Crea una cuenta en Stripe y copia la clave secreta de **modo de prueba** (`sk_test_...`).
2. Ponla en `.env` como `STRIPE_SECRET_KEY` y reinicia.
3. Tarjeta de prueba: `4242 4242 4242 4242`, cualquier fecha futura y cualquier CVC.
Verifica en tu cuenta que la moneda `dop` esté disponible; si no, cambia `CURRENCY`.
Sin clave, los pedidos con tarjeta quedan pendientes.

## Correos (opcional)
Configura las variables `SMTP_*` del `.env`. Sin ellas, los correos solo aparecen en la consola.

## Estructura
```
app.py            servidor y API
static/index.html tienda
static/app.js     lógica de la tienda
static/style.css  estilos
static/admin.html panel de administración
rovelle.db        base de datos (se crea al iniciar)
```

## Roles
- **cliente:** compra y consulta sus pedidos.
- **inventario:** ve pedidos, marca "En preparación" y ajusta existencias.
- **admin:** todo lo anterior, más productos, usuarios y reportes.
Para volver administrador a alguien, entra a `/admin` > Usuarios y cambia su rol.

## Respaldo
Copia el archivo `rovelle.db` y la carpeta `static/uploads/` periódicamente.
