# Rovelle — Registro de cambios

## v3.0 (respecto a v2.0) — versión con backend real

### Nuevo
- **Backend en Python (Flask) con base de datos SQLite** con las tablas del esquema: CLIENTE, CATEGORIA, PRODUCTO, PEDIDO, DETALLE_PEDIDO y PAGO, más PRODUCTO_STOCK (existencias por talla, RF-09).
- **Cuentas reales:** contraseñas con hash (Werkzeug), sesión por cookie HttpOnly, límite de intentos de login y roles cliente / inventario / admin (RF-12).
- **Pedidos en el servidor:** precios y total (con ITBIS 18 %) calculados en el servidor, validación de stock y descuento atómico de existencias.
- **Pago con tarjeta mediante Stripe Checkout** (modo prueba o real, con tu clave). Rovelle no guarda datos de tarjeta. Transferencia y contra entrega quedan como pendientes.
- **Correos reales por SMTP** al crear un pedido y al cambiar su estado (RF-11).
- **Panel de administración** en `/admin` (RF-08, 10, 13, 14): pedidos y cambio de estado, productos (crear, editar, ocultar, subir imagen), inventario por talla, usuarios (rol y activación) y reporte de ventas.
- **Imágenes reales de productos** (subida desde el panel).
- **Cancelación de pedidos** con devolución de stock; el cliente solo cancela pedidos pendientes.
- Documentación: README con instalación y configuración, `.env.example`.

### Cambiado
- El catálogo, el stock, la sesión y los pedidos ya no viven en el navegador: vienen de la API.
- Se quitó el botón "Avanzar estado (demo)": ahora el estado lo cambia el personal desde el panel.
- Contraseña mínima de 8 caracteres.

### Seguridad
- Consultas SQL parametrizadas, protección CSRF por cabecera personalizada, cabeceras de seguridad, validación de tipo y tamaño de imágenes.

### Pendiente
- Despliegue en un servidor con HTTPS, webhook de Stripe para producción, recuperación de contraseña (RF-01), pruebas automáticas y devoluciones/reembolsos.
