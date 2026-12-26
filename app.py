import os
import secrets
import smtplib
import threading
import time
import pyodbc
from datetime import datetime, timedelta
from email.message import EmailMessage
from flask import Flask, request, jsonify, render_template, redirect, session
from flask_cors import CORS
from werkzeug.security import generate_password_hash

app = Flask(__name__)
app.secret_key = os.environ.get('FLASK_SECRET_KEY', secrets.token_hex(32))
CORS(app, supports_credentials=True)

# ==========================================
# CREDENCIALES DESDE VARIABLES DE ENTORNO (AZURE)
# ==========================================
SERVER = os.environ.get('DB_SERVER', 'pucpanaliticgrupo4.database.windows.net')
DATABASE = os.environ.get('DB_NAME', 'TU_BASE_DE_DATOS')
USERNAME = os.environ.get('DB_USER', 'TU_USUARIO')
PASSWORD = os.environ.get('DB_PASSWORD', 'TU_PASSWORD')
DRIVER = '{ODBC Driver 18 for SQL Server}'

# Variables SMTP para envío inmediato de correos
SMTP_HOST = os.environ.get('SMTP_HOST', 'smtp.office365.com')
SMTP_PORT = int(os.environ.get('SMTP_PORT', '587'))
SMTP_USER = os.environ.get('SMTP_USER', '')
SMTP_PASSWORD = os.environ.get('SMTP_PASSWORD', '')
APP_BASE_URL = os.environ.get(
    'APP_BASE_URL',
    'https://llantaspro-grupo4-arhvfphxemgafkct.westus3-01.azurewebsites.net'
).rstrip('/')


def get_db_connection():
    conn_str = (
        f'DRIVER={DRIVER};'
        f'SERVER=tcp:{SERVER},1433;'
        f'DATABASE={DATABASE};'
        f'UID={USERNAME};'
        f'PWD={PASSWORD};'
        'Encrypt=yes;TrustServerCertificate=no;Connection Timeout=30;'
    )
    return pyodbc.connect(conn_str)


# ==========================================
# UTILIDADES DE CORREO (ENVÍO INMEDIATO + REINTENTOS)
# ==========================================
def enviar_correo_smtp(destinatario, asunto, cuerpo):
    if not SMTP_USER or not SMTP_PASSWORD:
        raise ValueError("Faltan configurar SMTP_USER o SMTP_PASSWORD en Azure.")

    msg = EmailMessage()
    msg['Subject'] = asunto
    msg['From'] = SMTP_USER
    msg['To'] = destinatario
    msg.set_content(cuerpo)

    with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=15) as server:
        server.starttls()
        server.login(SMTP_USER, SMTP_PASSWORD)
        server.send_message(msg)


def enviar_correo_seguro(destinatario, asunto, cuerpo):
    try:
        enviar_correo_smtp(destinatario, asunto, cuerpo)
    except Exception as e:
        print(f"[ERROR SMTP] No se pudo enviar a {destinatario}: {e}")


def enviar_verificacion_con_reintentos(id_usuario, destinatario, nombre, token, max_reintentos=3):
    link = f"{APP_BASE_URL}/api/verificar?token={token}"
    asunto = "Verifica tu cuenta en Llantas PRO"
    cuerpo = (
        f"Hola {nombre},\n\n"
        f"Gracias por registrarte en Llantas PRO.\n"
        f"Haz clic en el siguiente enlace para activar tu cuenta (válido por 24 horas):\n\n"
        f"{link}\n\n"
        f"Si no creaste esta cuenta, ignora este mensaje."
    )

    for intento in range(1, max_reintentos + 1):
        conn = None
        try:
            conn = get_db_connection()
            cur = conn.cursor()
            cur.execute(
                "SELECT EstadoCorreo, Verificado FROM G4.USUARIOS WHERE IdUsuario = ?",
                (id_usuario,)
            )
            row = cur.fetchone()
            if not row or row[0] == 'ENVIADO' or row[1] == 1:
                return

            enviar_correo_smtp(destinatario, asunto, cuerpo)

            cur.execute("""
                UPDATE G4.USUARIOS
                SET EstadoCorreo = 'ENVIADO',
                    IntentosEnvio = ?,
                    UltimoErrorCorreo = NULL
                WHERE IdUsuario = ?
            """, (intento, id_usuario))
            conn.commit()
            return

        except Exception as e:
            if conn:
                cur = conn.cursor()
                estado = 'ERROR' if intento == max_reintentos else 'PENDIENTE'
                cur.execute("""
                    UPDATE G4.USUARIOS
                    SET EstadoCorreo = ?,
                        IntentosEnvio = ?,
                        UltimoErrorCorreo = ?
                    WHERE IdUsuario = ?
                """, (estado, intento, str(e)[:450], id_usuario))
                conn.commit()
            if intento < max_reintentos:
                time.sleep(2 * intento)
        finally:
            if conn:
                conn.close()


# ==========================================
# RUTA PRINCIPAL (CARGA llantas_pro.html)
# ==========================================
@app.route('/')
def index():
    return render_template('llantas_pro.html')


# ==========================================
# AUTENTICACIÓN CON MICROSOFT (AZURE EASY AUTH)
# ==========================================
@app.route('/verificar-acceso', methods=['GET'])
def verificar_acceso():
    correo_ms = (request.headers.get('X-MS-CLIENT-PRINCIPAL-NAME') or '').strip().lower()
    if not correo_ms:
        return redirect('/')

    nombre_ms = correo_ms.split('@')[0].replace('.', ' ').title()
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT IdUsuario, Nombre, Verificado FROM G4.USUARIOS WHERE Correo = ?",
            (correo_ms,)
        )
        row = cursor.fetchone()

        if row:
            id_usuario, nombre_db, verificado = row[0], row[1], row[2]
            if not verificado:
                cursor.execute("""
                    UPDATE G4.USUARIOS
                    SET Verificado = 1, TokenVerificacion = NULL, TokenExpira = NULL
                    WHERE IdUsuario = ?
                """, (id_usuario,))
                conn.commit()
            nombre_final = nombre_db or nombre_ms
        else:
            # Usuario nuevo autenticado por Microsoft: registrar ya verificado
            pwd_aleatorio = generate_password_hash(secrets.token_urlsafe(24))
            cursor.execute("""
                INSERT INTO G4.USUARIOS (Nombre, Correo, PasswordHash, Verificado, EstadoCorreo)
                OUTPUT INSERTED.IdUsuario
                VALUES (?, ?, ?, 1, 'ENVIADO')
            """, (nombre_ms, correo_ms, pwd_aleatorio))
            id_usuario = cursor.fetchone()[0]
            conn.commit()
            nombre_final = nombre_ms

        session['id_usuario'] = id_usuario
        session['nombre'] = nombre_final
        session['correo'] = correo_ms
        session['auth_provider'] = 'microsoft'
    except Exception as e:
        if conn:
            conn.rollback()
        print(f"[ERROR EASY AUTH] {e}")
        return redirect('/?error_auth=1')
    finally:
        if conn:
            conn.close()

    return redirect('/?login=ok')


@app.route('/api/sesion-actual', methods=['GET'])
def sesion_actual():
    return jsonify({
        'autenticado': 'id_usuario' in session,
        'id_usuario': session.get('id_usuario'),
        'nombre': session.get('nombre'),
        'correo': session.get('correo'),
        'auth_provider': session.get('auth_provider')
    })


@app.route('/cerrar-sesion', methods=['GET'])
def cerrar_sesion():
    session.clear()
    return redirect('/.auth/logout?post_logout_redirect_uri=/')


# ==========================================
# API: REGISTRO, ESTADO Y VERIFICACIÓN DE USUARIOS
# ==========================================
@app.route('/api/registro', methods=['POST'])
def registrar_usuario():
    data = request.get_json(silent=True) or {}
    nombre = (data.get('nombre') or '').strip()
    correo = (data.get('correo') or '').strip().lower()
    password = data.get('password') or ''

    if not nombre or not correo or '@' not in correo or len(password) < 6:
        return jsonify({'ok': False, 'error': 'Datos inválidos o contraseña menor a 6 caracteres.'}), 400

    token = secrets.token_urlsafe(32)
    expira = datetime.utcnow() + timedelta(hours=24)
    pwd_hash = generate_password_hash(password)

    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()

        cursor.execute("SELECT IdUsuario FROM G4.USUARIOS WHERE Correo = ?", (correo,))
        if cursor.fetchone():
            return jsonify({'ok': False, 'error': 'Este correo ya está registrado.'}), 409

        cursor.execute("""
            INSERT INTO G4.USUARIOS (Nombre, Correo, PasswordHash, TokenVerificacion, TokenExpira, EstadoCorreo)
            OUTPUT INSERTED.IdUsuario
            VALUES (?, ?, ?, ?, ?, 'PENDIENTE')
        """, (nombre, correo, pwd_hash, token, expira))
        id_usuario = cursor.fetchone()[0]
        conn.commit()

    except Exception as e:
        if conn:
            conn.rollback()
        return jsonify({'ok': False, 'error': str(e)}), 500
    finally:
        if conn:
            conn.close()

    threading.Thread(
        target=enviar_verificacion_con_reintentos,
        args=(id_usuario, correo, nombre, token),
        daemon=True
    ).start()

    return jsonify({
        'ok': True,
        'id_usuario': id_usuario,
        'estado_correo': 'PENDIENTE',
        'mensaje': 'Cuenta creada. Enviando correo de verificación...'
    }), 201


@app.route('/api/estado-correo/<int:id_usuario>', methods=['GET'])
def estado_correo(id_usuario):
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT EstadoCorreo, Verificado, IntentosEnvio, UltimoErrorCorreo
            FROM G4.USUARIOS WHERE IdUsuario = ?
        """, (id_usuario,))
        row = cursor.fetchone()
        if not row:
            return jsonify({'ok': False, 'error': 'Usuario no encontrado'}), 404
        return jsonify({
            'ok': True,
            'estado_correo': row[0],
            'verificado': bool(row[1]),
            'intentos': row[2],
            'ultimo_error': row[3]
        })
    finally:
        if conn:
            conn.close()


@app.route('/api/verificar', methods=['GET'])
def verificar_cuenta():
    token = request.args.get('token', '').strip()
    if not token:
        return "Token inválido.", 400

    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE G4.USUARIOS
            SET Verificado = 1, TokenVerificacion = NULL, TokenExpira = NULL
            WHERE TokenVerificacion = ? AND TokenExpira > SYSUTCDATETIME() AND Verificado = 0
        """, (token,))
        conn.commit()
        if cursor.rowcount == 0:
            return "El enlace ya fue usado o expiró.", 400
    finally:
        if conn:
            conn.close()

    return redirect('/?verificado=ok')


# ==========================================
# API: PROCESAR VENTA Y GUARDAR EN AZURE SQL
# ==========================================
@app.route('/api/procesar-venta', methods=['POST'])
def procesar_venta():
    data = request.get_json(silent=True) or {}
    cliente_id = data.get('cliente_id') or session.get('id_usuario')
    vendedor_id = data.get('vendedor_id', 1)
    almacen_id = data.get('almacen_id', 1)
    items = data.get('items', [])
    correo_cliente = (data.get('correo') or session.get('correo') or '').strip()

    if not items:
        return jsonify({'error': 'El carrito está vacío'}), 400

    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()

        total_venta = sum(item['precio'] * item['cantidad'] for item in items)
        fecha_actual = datetime.now()

        cursor.execute("""
            INSERT INTO G4.VENTAS (cliente_id, vendedor_id, almacen_id, fecha_venta, total)
            OUTPUT INSERTED.venta_id
            VALUES (?, ?, ?, ?, ?)
        """, (cliente_id, vendedor_id, almacen_id, fecha_actual, total_venta))
        
        venta_id = cursor.fetchone()[0]

        for item in items:
            subtotal = item['precio'] * item['cantidad']
            cursor.execute("""
                INSERT INTO G4.DETALLE_VENTA (venta_id, producto_id, cantidad, precio_unitario, subtotal)
                VALUES (?, ?, ?, ?, ?)
            """, (venta_id, item['producto_id'], item['cantidad'], item['precio'], subtotal))

            cursor.execute("""
                UPDATE G4.PRODUCTOS
                SET stock = stock - ?
                WHERE producto_id = ?
            """, (item['cantidad'], item['producto_id']))

        conn.commit()
        numero_boleta = f"B001-{str(venta_id).zfill(6)}"

        if correo_cliente and '@' in correo_cliente:
            asunto = f"Comprobante de compra {numero_boleta} - Llantas PRO"
            cuerpo = (
                f"Gracias por tu compra en Llantas PRO.\n\n"
                f"Comprobante: {numero_boleta}\n"
                f"Fecha: {fecha_actual.strftime('%d/%m/%Y %H:%M')}\n"
                f"Total: S/ {total_venta:,.2f}\n"
            )
            threading.Thread(
                target=enviar_correo_seguro,
                args=(correo_cliente, asunto, cuerpo),
                daemon=True
            ).start()

        return jsonify({
            'status': 'ok',
            'venta_id': venta_id,
            'boleta': numero_boleta,
            'total': total_venta
        }), 201

    except Exception as e:
        if conn:
            conn.rollback()
        return jsonify({'error': str(e)}), 500
    finally:
        if conn:
            conn.close()


if __name__ == '__main__':
    app.run()
