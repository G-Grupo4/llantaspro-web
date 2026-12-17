import os
import pyodbc
from datetime import datetime
from flask import Flask, request, jsonify, render_template
from flask_cors import CORS

app = Flask(__name__)
CORS(app)

# ==========================================
# CREDENCIALES DESDE VARIABLES DE ENTORNO (AZURE)
# ==========================================
SERVER = os.environ.get('DB_SERVER', 'pucpanaliticgrupo4.database.windows.net')
DATABASE = os.environ.get('DB_NAME', 'TU_BASE_DE_DATOS')
USERNAME = os.environ.get('DB_USER', 'TU_USUARIO')
PASSWORD = os.environ.get('DB_PASSWORD', 'TU_PASSWORD')
DRIVER = '{ODBC Driver 18 for SQL Server}'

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
# RUTA PRINCIPAL (CARGA llantas_pro.html)
# ==========================================
@app.route('/')
def index():
    return render_template('llantas_pro.html')

# ==========================================
# API: PROCESAR VENTA Y GUARDAR EN AZURE SQL
# ==========================================
@app.route('/api/procesar-venta', methods=['POST'])
def procesar_venta():
    data = request.json
    cliente_id = data.get('cliente_id')
    vendedor_id = data.get('vendedor_id', 1)
    almacen_id = data.get('almacen_id', 1)
    items = data.get('items', [])

    if not items:
        return jsonify({'error': 'El carrito está vacío'}), 400

    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()

        total_venta = sum(item['precio'] * item['cantidad'] for item in items)
        fecha_actual = datetime.now()

        # 1. Insertar cabecera en G4.VENTAS
        cursor.execute("""
            INSERT INTO G4.VENTAS (cliente_id, vendedor_id, almacen_id, fecha_venta, total)
            OUTPUT INSERTED.venta_id
            VALUES (?, ?, ?, ?, ?)
        """, (cliente_id, vendedor_id, almacen_id, fecha_actual, total_venta))
        
        venta_id = cursor.fetchone()[0]

        # 2. Insertar detalles en G4.DETALLE_VENTA y descontar stock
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