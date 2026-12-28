
from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify
import os, datetime, urllib.parse, unicodedata, secrets
import psycopg2, psycopg2.extras
from werkzeug.security import generate_password_hash, check_password_hash
from functools import wraps

app=Flask(__name__)
app.secret_key=os.environ.get('SECRET_KEY','CAMBIAR_SECRET_KEY_DMS')
PHONE='Sucursal Perico: 3884794349 | Sucursal El Carmen: 3885911211'

class PGCursor:
    def __init__(self, cur):
        self.cur=cur
        self.lastrowid=None
    def _sql(self, sql):
        return sql.replace('?', '%s')
    def execute(self, sql, params=None):
        q=self._sql(sql)
        s=q.strip().lower()
        if s.startswith('insert into clients') and 'returning id' not in s:
            q += ' RETURNING id'
        if s.startswith('insert into orders') and 'returning id' not in s:
            q += ' RETURNING id'
        self.cur.execute(q, params or ())
        if s.startswith('insert into clients') or s.startswith('insert into orders'):
            try:
                row=self.cur.fetchone(); self.lastrowid=row['id'] if row else None
            except Exception:
                self.lastrowid=None
        return self
    def executemany(self, sql, seq):
        self.cur.executemany(self._sql(sql), seq)
        return self
    def executescript(self, script):
        for part in script.split(';'):
            st=part.strip()
            if not st: continue
            st=st.replace('id INTEGER PRIMARY KEY','id SERIAL PRIMARY KEY')
            st=st.replace('REAL','NUMERIC')
            st=st.replace('user TEXT','username TEXT')
            self.cur.execute(st)
        return self
    def fetchone(self): return self.cur.fetchone()
    def fetchall(self): return self.cur.fetchall()

class PGConn:
    def __init__(self):
        url=os.environ.get('DATABASE_URL','').strip()
        if not url:
            raise RuntimeError('Falta DATABASE_URL. En Render agregá la variable DATABASE_URL de PostgreSQL.')
        self.conn=psycopg2.connect(url, cursor_factory=psycopg2.extras.RealDictCursor)
    def cursor(self): return PGCursor(self.conn.cursor())
    def execute(self, sql, params=None):
        cur=self.cursor(); return cur.execute(sql, params)
    def commit(self): return self.conn.commit()
    def close(self): return self.conn.close()

def db():
    return PGConn()


def login_required(view_func):
    """Exige que exista una sesión iniciada."""
    @wraps(view_func)
    def wrapped_view(*args, **kwargs):
        if not session.get('user'):
            return redirect(url_for('login'))
        return view_func(*args, **kwargs)
    return wrapped_view


def role_required(*allowed_roles):
    """Exige sesión iniciada y uno de los roles autorizados."""
    def decorator(view_func):
        @wraps(view_func)
        def wrapped_view(*args, **kwargs):
            if not session.get('user'):
                return redirect(url_for('login'))
            if session.get('role') not in allowed_roles:
                flash('No tenés permisos para acceder a esta sección.')
                return redirect(url_for('index') if 'index' in app.view_functions else '/')
            return view_func(*args, **kwargs)
        return wrapped_view
    return decorator

def today(): return datetime.date.today().isoformat()
def now(): return datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
def money(v):
    try: return float(v or 0)
    except: return 0

def prefix(doc): return 'FAC' if doc=='Pedido/Factura' else 'PRE'


def next_code(doc,module):
    con=db()
    n=con.execute('SELECT COUNT(*) c FROM orders WHERE document_type=? AND order_module=?',(doc,module)).fetchone()['c']+1
    con.close()
    mod={'General':'GEN','Indumentaria':'IND','Birretes/Estolas':'EGR','Egresaditos':'EGA'}[module]
    return f'{prefix(doc)}-{mod}-{n:06d}'


def save_client(cur,name,phone,address):
    name=(name or '').strip(); phone=(phone or '').strip(); address=(address or '').strip()
    if not name: return None
    old=cur.execute('SELECT * FROM clients WHERE name=? AND phone=?',(name,phone)).fetchone()
    if old:
        cur.execute('UPDATE clients SET address=? WHERE id=?',(address,old['id']))
        return old['id']
    cur.execute('INSERT INTO clients(name,phone,address) VALUES(?,?,?)',(name,phone,address))
    return cur.lastrowid


def register_cash_payment(cur, oid, code, concept, amount, method, note):
    cur.execute('INSERT INTO payments(order_id,dt,concept,amount,method,note,username) VALUES(?,?,?,?,?,?,?)',(oid,now(),concept,amount,method,note,session.get('user','admin')))
    cur.execute('INSERT INTO cash(date,dt,type,concept,amount,method,order_id,username,note) VALUES(?,?,?,?,?,?,?,?,?)',(today(),now(),'Ingreso',f'{concept} {code}',amount,method,oid,session.get('user','admin'),note))


def common_order_insert(cur, doc, module, subtotal, extra):
    code=next_code(doc,module)
    cid=save_client(cur, request.form.get('client_name'), request.form.get('client_phone'), request.form.get('client_address'))
    discount=money(request.form.get('discount')); total=max(0,subtotal-discount)
    deposit = 0 if doc == 'Presupuesto' or module == 'Egresaditos' else money(request.form.get('deposit'))
    balance=max(0,total-deposit)
    vals=(code,doc,module,request.form.get('reception_channel'),cid,request.form.get('client_name'),request.form.get('client_phone'),request.form.get('client_address'),request.form.get('client_dni_cuit'),request.form.get('date_taken') or today(),request.form.get('date_delivery'),request.form.get('status'),request.form.get('receptionist'),request.form.get('client_notes'),extra.get('school_name'),extra.get('school_grade'),extra.get('fabric_type'),extra.get('team_design_notes'),discount,subtotal,total,deposit,balance,request.form.get('payment_method'),request.form.get('payment_note'),now())
    cur.execute('''INSERT INTO orders(code,document_type,order_module,reception_channel,client_id,client_name,client_phone,client_address,client_dni_cuit,date_taken,date_delivery,status,receptionist,client_notes,school_name,school_grade,fabric_type,team_design_notes,discount,subtotal,total,deposit,balance,payment_method,payment_note,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''', vals)
    oid=cur.lastrowid

    if deposit>0:
        register_cash_payment(
            cur,
            oid,
            code,
            f'[{module}] Seña',
            deposit,
            request.form.get('payment_method'),
            request.form.get('payment_note')
        )

    return oid,code


def whatsapp_url(order, msg=None):
    phone=(order['client_phone'] or '').replace(' ','').replace('-','')
    if not phone: return ''
    text=msg or f"Hola, desde DMS Sublimaciones te informamos que tu pedido {order['code']} está en estado: {order['status']}. Saldo pendiente: ${order['balance']:.2f}."
    return 'https://wa.me/54'+phone+'?text='+urllib.parse.quote(text)


def whatsapp_message_for_order(order):
    """Arma el mensaje usando la plantilla configurada para el estado del pedido."""
    status = (order.get('status') or '').strip().lower()
    status_keys = {
        'ingresado': 'ingresado',
        'ingreso': 'ingresado',
        'en diseño': 'diseno',
        'en diseno': 'diseno',
        'diseño': 'diseno',
        'diseno': 'diseno',
        'en producción': 'produccion',
        'en produccion': 'produccion',
        'producción': 'produccion',
        'produccion': 'produccion',
        'terminado': 'terminado',
        'entregado': 'entregado',
    }
    status_key = status_keys.get(status)
    template_message = None

    if status_key:
        con = db()
        try:
            row = con.execute(
                'SELECT message FROM whatsapp_templates WHERE status_key=?',
                (status_key,)
            ).fetchone()
            if row:
                template_message = row.get('message')
        finally:
            con.close()

    values = {
        'cliente': order.get('client_name') or 'cliente',
        'pedido': order.get('code') or str(order.get('id') or ''),
        'total': f"{money(order.get('total')):.2f}",
        'deposito': f"{money(order.get('deposit')):.2f}",
        'saldo': f"{money(order.get('balance')):.2f}",
    }

    if template_message:
        try:
            return template_message.format(**values)
        except (KeyError, ValueError):
            # Si una plantilla contiene una variable desconocida, no bloquear WhatsApp.
            pass

    return (
        f"Hola {values['cliente']}, desde DMS Sublimaciones te informamos que "
        f"tu pedido #{values['pedido']} está en estado: {order.get('status') or 'actualizado'}. "
        f"Saldo pendiente: ${values['saldo']}."
    )


def day_totals(cur, date):
    efectivo = cur.execute("SELECT COALESCE(SUM(amount),0) s FROM cash WHERE date=? AND method='Efectivo' AND type!='Gasto'", (date,)).fetchone()['s']
    transferencia = cur.execute("SELECT COALESCE(SUM(amount),0) s FROM cash WHERE date=? AND method='Transferencia' AND type!='Gasto'", (date,)).fetchone()['s']
    gastos_ef = cur.execute("SELECT COALESCE(SUM(amount),0) s FROM cash WHERE date=? AND method='Efectivo' AND type='Gasto'", (date,)).fetchone()['s']
    gastos_tr = cur.execute("SELECT COALESCE(SUM(amount),0) s FROM cash WHERE date=? AND method='Transferencia' AND type='Gasto'", (date,)).fetchone()['s']
    return efectivo, transferencia, gastos_ef, gastos_tr


def category_code(text):
    text=(text or 'GEN').strip().upper()
    text=''.join(c for c in unicodedata.normalize('NFD', text) if unicodedata.category(c)!='Mn')
    letters=''.join(c for c in text if c.isalnum())
    return (letters or 'GEN')[:3].ljust(3,'X')

def next_inventory_code(cur, category, category_prefix=None):
    prefix=category_code(category_prefix or category)
    row=cur.execute("SELECT sku FROM inventory WHERE sku LIKE ? ORDER BY id DESC LIMIT 1",(prefix+'-%',)).fetchone()
    if not row or not row['sku']:
        n=1
    else:
        try: n=int(row['sku'].split('-')[-1])+1
        except: n=1
    return f"{prefix}-{n:03d}"


def init():
    con = db()
    cur = con.cursor()

    cur.executescript("""
    CREATE TABLE IF NOT EXISTS users(
        id INTEGER PRIMARY KEY,
        username TEXT UNIQUE,
        password_hash TEXT,
        role TEXT,
        active TEXT
    );

    CREATE TABLE IF NOT EXISTS clients(
        id INTEGER PRIMARY KEY,
        name TEXT,
        phone TEXT,
        address TEXT
    );

    CREATE TABLE IF NOT EXISTS inventory_categories(
        id INTEGER PRIMARY KEY,
        name TEXT UNIQUE,
        code TEXT UNIQUE
    );

    CREATE TABLE IF NOT EXISTS inventory(
        id INTEGER PRIMARY KEY,
        sku TEXT,
        category TEXT,
        item TEXT,
        detail TEXT,
        unit TEXT,
        cost_price REAL,
        retail_price REAL,
        wholesale_price REAL,
        stock_qty REAL,
        min_stock REAL,
        active TEXT
    );

    CREATE TABLE IF NOT EXISTS orders(
        id INTEGER PRIMARY KEY,
        code TEXT,
        document_type TEXT,
        order_module TEXT,
        reception_channel TEXT,
        client_id INTEGER,
        client_name TEXT,
        client_phone TEXT,
        client_address TEXT,
        client_dni_cuit TEXT,
        date_taken TEXT,
        date_delivery TEXT,
        status TEXT,
        receptionist TEXT,
        client_notes TEXT,
        school_name TEXT,
        school_grade TEXT,
        fabric_type TEXT,
        team_design_notes TEXT,
        discount REAL,
        subtotal REAL,
        total REAL,
        deposit REAL,
        balance REAL,
        payment_method TEXT,
        payment_note TEXT,
        created_at TEXT
    );

    CREATE TABLE IF NOT EXISTS general_items(
        id INTEGER PRIMARY KEY,
        order_id INTEGER,
        inventory_id INTEGER,
        product TEXT,
        detail TEXT,
        qty REAL,
        unit_price REAL,
        subtotal REAL
    );

    CREATE TABLE IF NOT EXISTS apparel_items(
        id INTEGER PRIMARY KEY,
        order_id INTEGER,
        article TEXT,
        person_name TEXT,
        number TEXT,
        upper_size TEXT,
        lower_size TEXT,
        price REAL
    );

    CREATE TABLE IF NOT EXISTS apparel_sponsors(
        id INTEGER PRIMARY KEY,
        order_id INTEGER,
        garment_part TEXT,
        location TEXT,
        sponsor_name TEXT,
        note TEXT
    );

    CREATE TABLE IF NOT EXISTS grad_items(
        id INTEGER PRIMARY KEY,
        order_id INTEGER,
        person_name TEXT,
        cap_size TEXT,
        stole_size TEXT,
        note TEXT,
        price REAL
    );

    CREATE TABLE IF NOT EXISTS payments(
        id INTEGER PRIMARY KEY,
        order_id INTEGER,
        dt TEXT,
        concept TEXT,
        amount REAL,
        method TEXT,
        note TEXT,
        user TEXT
    );

    CREATE TABLE IF NOT EXISTS cash(
        id INTEGER PRIMARY KEY,
        date TEXT,
        dt TEXT,
        type TEXT,
        concept TEXT,
        amount REAL,
        method TEXT,
        order_id INTEGER,
        user TEXT,
        note TEXT
    );

    CREATE TABLE IF NOT EXISTS cash_sessions(
        id INTEGER PRIMARY KEY,
        date TEXT,
        opened_at TEXT,
        closed_at TEXT,
        opening_cash REAL,
        closing_cash REAL,
        total_efectivo REAL,
        total_transferencia REAL,
        total_gastos REAL,
        final_cash REAL,
        user TEXT,
        notes TEXT,
        status TEXT
    );

    CREATE TABLE IF NOT EXISTS whatsapp_templates(
        id INTEGER PRIMARY KEY,
        status_key TEXT UNIQUE,
        title TEXT,
        message TEXT
    );

    CREATE TABLE IF NOT EXISTS egresaditos_students(
        id INTEGER PRIMARY KEY,
        order_id INTEGER,
        student_name TEXT,
        garment_name TEXT,
        printed_name TEXT,
        shirt_size TEXT,
        jacket_size TEXT,
        detail TEXT,
        payment_type TEXT,
        normal_price REAL DEFAULT 0,
        final_price REAL DEFAULT 0,
        reservation_plan REAL DEFAULT 0
    );

    CREATE TABLE IF NOT EXISTS egresaditos_installments(
        id INTEGER PRIMARY KEY,
        order_id INTEGER,
        installment_number INTEGER,
        due_date TEXT
    );

    CREATE TABLE IF NOT EXISTS egresaditos_payments(
        id INTEGER PRIMARY KEY,
        order_id INTEGER,
        student_id INTEGER,
        payment_type TEXT,
        installment_number INTEGER,
        amount REAL DEFAULT 0,
        payment_date TEXT,
        payment_method TEXT,
        note TEXT
    );
    """)

    # ============================================================
    # COLUMNAS ADICIONALES DEL SISTEMA
    # ============================================================

    try:
        cur.execute(
            "ALTER TABLE apparel_items "
            "ADD COLUMN IF NOT EXISTS number TEXT"
        )
        con.commit()
    except Exception as e:
        con.conn.rollback()
        print("ERROR apparel_items number:", e)

    # DNI/CUIT del cliente en pedidos existentes y nuevos
    try:
        cur.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS client_dni_cuit TEXT")
        con.commit()
        print("OK client_dni_cuit")
    except Exception as e:
        con.conn.rollback()
        print("ERROR client_dni_cuit:", e)

    try:
        cur.execute(
            "ALTER TABLE orders "
            "ADD COLUMN IF NOT EXISTS finished_at TEXT"
        )
        con.commit()
        print("OK finished_at")
    except Exception as e:
        con.conn.rollback()
        print("ERROR finished_at:", e)

    # ============================================================
    # TALLE DE TOGA PARA BIRRETES / ESTOLAS
    # ============================================================

    try:
        cur.execute("""
            ALTER TABLE grad_items
            ADD COLUMN IF NOT EXISTS toga_size TEXT
        """)
        con.commit()
        print("OK: columna toga_size en grad_items")
    except Exception as e:
        con.conn.rollback()
        print("ERROR columna toga_size:", e)

    # ============================================================
    # DATOS DE TALLER PARA EGRESADITOS
    # ============================================================

    try:
        cur.execute("""
            ALTER TABLE egresaditos_students
            ADD COLUMN IF NOT EXISTS printed_name TEXT
        """)

        cur.execute("""
            ALTER TABLE egresaditos_students
            ADD COLUMN IF NOT EXISTS hoodie_size TEXT
        """)

        con.commit()
        print("OK: columnas de taller de Egresaditos")

    except Exception as e:
        con.conn.rollback()
        print("ERROR columnas de taller Egresaditos:", e)

    # ============================================================
    # USUARIOS INICIALES
    # ============================================================

    if cur.execute(
        "SELECT COUNT(*) c FROM users"
    ).fetchone()["c"] == 0:

        cur.execute(
            """
            INSERT INTO users(
                username, password_hash, role, active
            )
            VALUES(?,?,?,?)
            """,
            (
                os.environ.get("ADMIN_USERNAME", "admin"),
                generate_password_hash(
                    os.environ.get("ADMIN_PASSWORD", "admin")
                ),
                "Admin",
                "Sí"
            )
        )

        cur.execute(
            """
            INSERT INTO users(
                username, password_hash, role, active
            )
            VALUES(?,?,?,?)
            """,
            (
                "caja",
                generate_password_hash("caja123"),
                "Caja",
                "Sí"
            )
        )

        cur.execute(
            """
            INSERT INTO users(
                username, password_hash, role, active
            )
            VALUES(?,?,?,?)
            """,
            (
                "produccion",
                generate_password_hash("produccion123"),
                "Producción",
                "Sí"
            )
        )

    # ============================================================
    # CATEGORÍAS INICIALES
    # ============================================================

    if cur.execute(
        "SELECT COUNT(*) c FROM inventory_categories"
    ).fetchone()["c"] == 0:

        cats = [
            ("Indumentaria", "IND"),
            ("Polímero", "POL"),
            ("Remeras", "REM"),
            ("Vidrios", "VID"),
            ("Escolar", "ESC")
        ]

        cur.executemany(
            "INSERT INTO inventory_categories(name,code) VALUES(?,?)",
            cats
        )

    # ============================================================
    # INVENTARIO INICIAL
    # ============================================================

    if cur.execute(
        "SELECT COUNT(*) c FROM inventory"
    ).fetchone()["c"] == 0:

        rows = [
            (
                "INS-001", "Insumos", "Taza blanca AAA",
                "Para sublimar", "u", 2200, 3500, 3000,
                5, 10, "Sí"
            ),
            (
                "INS-002", "Insumos", "Vinilo textil blanco",
                "Metro", "m", 1200, 2200, 1900,
                3, 10, "Sí"
            ),
            (
                "IND-001", "Indumentaria",
                "Remera Dry Fit Sublimada",
                "Frente completo", "u", 4200, 6500, 5900,
                12, 15, "Sí"
            ),
            (
                "IND-002", "Indumentaria", "Short deportivo",
                "Con logo", "u", 2500, 4000, 3500,
                8, 15, "Sí"
            ),
            (
                "EGR-001", "Egresados", "Birrete personalizado",
                "Color a elección", "u", 5000, 8500, 7500,
                10, 15, "Sí"
            ),
            (
                "EGR-002", "Egresados", "Estola personalizada",
                "Con nombre/logo", "u", 4500, 7500, 6500,
                10, 15, "Sí"
            )
        ]

        cur.executemany(
            """
            INSERT INTO inventory(
                sku, category, item, detail, unit,
                cost_price, retail_price, wholesale_price,
                stock_qty, min_stock, active
            )
            VALUES(?,?,?,?,?,?,?,?,?,?,?)
            """,
            rows
        )

    # ============================================================
    # MÍNIMO DE CANTIDAD PARA PRECIO MAYORISTA
    # ============================================================

    try:
        cur.execute(
            """
            ALTER TABLE inventory
            ADD COLUMN IF NOT EXISTS wholesale_min_qty
            INTEGER DEFAULT 1
            """
        )
    except Exception as e:
        con.conn.rollback()
        print("ERROR wholesale_min_qty:", e)

    # ============================================================
    # DATOS PERMANENTES DE ENTREGA
    # ============================================================

    try:
        cur.execute(
            """
            ALTER TABLE orders
            ADD COLUMN IF NOT EXISTS delivered_at TEXT
            """
        )
    except Exception as e:
        con.conn.rollback()
        print("ERROR delivered_at:", e)

    try:
        cur.execute(
            """
            ALTER TABLE orders
            ADD COLUMN IF NOT EXISTS delivery_final_payment
            REAL DEFAULT 0
            """
        )
    except Exception as e:
        con.conn.rollback()
        print("ERROR delivery_final_payment:", e)

    try:
        cur.execute(
            """
            ALTER TABLE orders
            ADD COLUMN IF NOT EXISTS delivery_payment_method TEXT
            """
        )
    except Exception as e:
        con.conn.rollback()
        print("ERROR delivery_payment_method:", e)

    # ============================================================
    # LISTA PUBLICA DE ALUMNOS PARA BIRRETES / ESTOLAS
    # ============================================================
    try:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS grad_rosters (
                id SERIAL PRIMARY KEY,
                order_id INTEGER UNIQUE NOT NULL,
                token TEXT UNIQUE NOT NULL,
                responsible_name TEXT DEFAULT '',
                institution_name TEXT DEFAULT '',
                course_name TEXT DEFAULT '',
                birrete_type TEXT DEFAULT '',
                birrete_font TEXT DEFAULT '',
                estola_font TEXT DEFAULT '',
                birrete_color TEXT DEFAULT '',
                estola_color TEXT DEFAULT '',
                birrete_text_color TEXT DEFAULT '',
                estola_text_color TEXT DEFAULT '',
                birrete_text TEXT DEFAULT '',
                estola_text TEXT DEFAULT '',
                submitted_at TEXT DEFAULT ''
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS grad_roster_students (
                id SERIAL PRIMARY KEY,
                roster_id INTEGER NOT NULL,
                student_name TEXT NOT NULL,
                article_name TEXT DEFAULT '',
                cap_size TEXT DEFAULT '',
                stole_size TEXT DEFAULT '',
                toga_size TEXT DEFAULT '',
                observations TEXT DEFAULT '',
                position INTEGER DEFAULT 0
            )
        """)
        # Migraciones seguras para las tablas que ya existían
        for column in [
            ('birrete_type', "TEXT DEFAULT ''"), ('birrete_font', "TEXT DEFAULT ''"),
            ('estola_font', "TEXT DEFAULT ''"), ('birrete_color', "TEXT DEFAULT ''"),
            ('estola_color', "TEXT DEFAULT ''"), ('birrete_text_color', "TEXT DEFAULT ''"),
            ('estola_text_color', "TEXT DEFAULT ''"), ('birrete_text', "TEXT DEFAULT ''"),
            ('estola_text', "TEXT DEFAULT ''")
        ]:
            cur.execute(f'ALTER TABLE grad_rosters ADD COLUMN IF NOT EXISTS {column[0]} {column[1]}')
        for column in [
            ('article_name', "TEXT DEFAULT ''"), ('cap_size', "TEXT DEFAULT ''"),
            ('stole_size', "TEXT DEFAULT ''"), ('toga_size', "TEXT DEFAULT ''"),
            ('observations', "TEXT DEFAULT ''"), ('price', 'REAL DEFAULT 0')
        ]:
            cur.execute(f'ALTER TABLE grad_roster_students ADD COLUMN IF NOT EXISTS {column[0]} {column[1]}')
        con.commit()
    except Exception as e:
        con.conn.rollback()
        print('ERROR creando tablas de lista de alumnos:', e)

    # ============================================================
    # GUARDAR CAMBIOS Y CERRAR BASE
    # ============================================================

    con.commit()
    con.close()


@app.route('/consulta', methods=['GET','POST'])
def consulta_cliente():

    pedido=None

    if request.method=='POST':

        code=(request.form.get('code') or '').strip()
        phone=(request.form.get('phone') or '').strip()

        con=db()

        pedido=con.execute(
            '''
            SELECT * FROM orders
            WHERE code=? AND client_phone=?
            ''',
            (code,phone)
        ).fetchone()

        con.close()

    return render_template(
        'consulta_cliente.html',
        pedido=pedido
    )
    
@app.route('/login',methods=['GET','POST'])
def login():
    if request.method=='POST':
        con=db(); cur=con.cursor()
        u=cur.execute('SELECT * FROM users WHERE username=? AND active=?',(request.form['username'],'Sí')).fetchone()
        con.close()
        if u and check_password_hash(u['password_hash'],request.form['password']):
            session['user']=u['username']; session['role']=u['role']
            return redirect('/')
        flash('Usuario o contraseña incorrectos')
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.clear(); return redirect('/login')

@app.route('/whatsapp-templates', methods=['GET','POST'])
@login_required
def whatsapp_templates():

    con=db()
    cur=con.cursor()

    defaults=[
        ('ingresado','Pedido ingresado','Hola {cliente}, tu pedido #{pedido} fue registrado correctamente. Total: ${total}. Seña: ${deposito}. Saldo: ${saldo}.'),
        ('diseno','En diseño','Hola {cliente}, tu pedido #{pedido} ya se encuentra en diseño.'),
        ('produccion','En producción','Hola {cliente}, tu pedido #{pedido} ya pasó a producción.'),
        ('terminado','Terminado','Hola {cliente}, tu pedido #{pedido} ya está terminado. Saldo pendiente: ${saldo}.'),
        ('entregado','Entregado','Hola {cliente}, gracias por retirar tu pedido #{pedido}.')
    ]

    for status_key,title,message in defaults:
        old=cur.execute(
            'SELECT * FROM whatsapp_templates WHERE status_key=?',
            (status_key,)
        ).fetchone()

        if not old:
            cur.execute(
                'INSERT INTO whatsapp_templates(status_key,title,message) VALUES(?,?,?)',
                (status_key,title,message)
            )

    if request.method=='POST':

        status_key=request.form.get('status_key')
        title=request.form.get('title')
        message=request.form.get('message')

        cur.execute(
            '''
            UPDATE whatsapp_templates
            SET title=?, message=?
            WHERE status_key=?
            ''',
            (title,message,status_key)
        )

        con.commit()
        con.close()

        return redirect('/whatsapp-templates')

    rows=cur.execute(
        'SELECT * FROM whatsapp_templates ORDER BY id'
    ).fetchall()

    con.commit()
    con.close()

    return render_template(
        'whatsapp_templates.html',
        rows=rows
    )
    
@app.route('/')
@login_required
def dashboard():
    con=db(); cur=con.cursor()
    ef,tr,gef,gtr=day_totals(cur,today())
    ingresos=ef+tr; gastos=gef+gtr
    orders=cur.execute('SELECT * FROM orders ORDER BY id DESC LIMIT 8').fetchall()
    open_cash=cur.execute("SELECT * FROM cash_sessions WHERE date=? AND status='Abierta' ORDER BY id DESC LIMIT 1",(today(),)).fetchone()
    con.close()
    return render_template('dashboard.html',ingresos=ingresos,gastos=gastos,efectivo=ef,transferencia=tr,gastos_ef=gef,gastos_tr=gtr,orders=orders,open_cash=open_cash)


def get_category_prefix(cur, category_name, manual_code=None):
    if manual_code:
        return category_code(manual_code)
    row=cur.execute('SELECT code FROM inventory_categories WHERE name=?',(category_name,)).fetchone()
    if row and row['code']:
        return row['code']
    return category_code(category_name)


@app.route('/users',methods=['GET','POST'])
@role_required('Admin')
def users():
    con=db(); cur=con.cursor()
    if request.method=='POST':
        username=request.form.get('username')
        password=request.form.get('password')
        role=request.form.get('role')
        if username and password:
            old=cur.execute('SELECT * FROM users WHERE username=?',(username,)).fetchone()
            if old:
                cur.execute('UPDATE users SET password_hash=?, role=?, active=? WHERE username=?',(generate_password_hash(password),role,'Sí',username))
            else:
                cur.execute('INSERT INTO users(username,password_hash,role,active) VALUES(?,?,?,?)',(username,generate_password_hash(password),role,'Sí'))
            con.commit()
        con.close()
        return redirect('/users')
    rows=cur.execute('SELECT id,username,role,active FROM users ORDER BY username').fetchall()
    con.close()
    return render_template('users.html',rows=rows)

@app.route('/users/<int:uid>/delete',methods=['POST'])
@role_required('Admin')
def user_delete(uid):
    con=db(); cur=con.cursor()
    cur.execute("UPDATE users SET active='No' WHERE id=?",(uid,))
    con.commit(); con.close()
    return redirect('/users')

@app.route('/inventory', methods=['GET', 'POST'])
@role_required('Admin', 'Caja', 'Producción')
def inventory():
    con = db()
    cur = con.cursor()

    # =====================================================
    # AGREGAR NUEVO ARTÍCULO
    # =====================================================
    if request.method == 'POST':

        category = request.form.get('category')

        sku = next_inventory_code(
            cur,
            category,
            get_category_prefix(
                cur,
                category,
                request.form.get('category_prefix')
            )
        )

        # Cantidad mínima para aplicar precio mayorista
        try:
            wholesale_min_qty = int(
                request.form.get('wholesale_min_qty') or 1
            )
        except (ValueError, TypeError):
            wholesale_min_qty = 1

        if wholesale_min_qty < 1:
            wholesale_min_qty = 1

        cur.execute(
            '''
            INSERT INTO inventory(
                sku,
                category,
                item,
                detail,
                unit,
                cost_price,
                retail_price,
                wholesale_price,
                wholesale_min_qty,
                stock_qty,
                min_stock,
                active
            )
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
            ''',
            (
                sku,
                category,
                request.form['item'],
                request.form.get('detail'),
                'u',
                0,
                money(request.form.get('retail_price')),
                money(request.form.get('wholesale_price')),
                wholesale_min_qty,
                money(request.form.get('stock_qty')),
                money(request.form.get('min_stock')),
                'Sí'
            )
        )

        con.commit()
        con.close()

        return redirect('/inventory')

    # =====================================================
    # BUSCADOR
    # =====================================================

    q = (request.args.get('q') or '').strip()

    if q:
        rows = cur.execute(
            '''
            SELECT *
            FROM inventory
            WHERE active != 'No'
            AND (
                sku LIKE ?
                OR item LIKE ?
                OR category LIKE ?
            )
            ORDER BY category, item
            ''',
            (
                f'%{q}%',
                f'%{q}%',
                f'%{q}%'
            )
        ).fetchall()

    else:
        rows = cur.execute(
            '''
            SELECT *
            FROM inventory
            WHERE active != 'No'
            ORDER BY category, item
            '''
        ).fetchall()

    # =====================================================
    # CATEGORÍAS
    # =====================================================

    categories = cur.execute(
        '''
        SELECT *
        FROM inventory_categories
        ORDER BY name
        '''
    ).fetchall()

    # =====================================================
    # AGRUPAR ARTÍCULOS POR CATEGORÍA
    # =====================================================

    grouped = {}

    for r in rows:
        grouped.setdefault(
            r['category'],
            []
        ).append(r)

    con.close()

    return render_template(
        'inventory.html',
        rows=rows,
        grouped=grouped,
        categories=categories,
        q=q
    )


@app.route('/inventory/category/add',methods=['POST'])
@role_required('Admin')
def inventory_category_add():
    con=db(); cur=con.cursor()
    name=(request.form.get('name') or '').strip()
    code=category_code(request.form.get('code') or name)
    if name:
        try:
            cur.execute('INSERT INTO inventory_categories(name,code) VALUES(?,?)',(name,code))
            con.commit()
        except Exception:
            pass
    con.close()
    return redirect('/inventory')

@app.route('/inventory/category/<int:cid>/delete', methods=['POST'])
@role_required('Admin')
def inventory_category_delete(cid):
    con = db()
    cur = con.cursor()

    categoria = cur.execute(
        'SELECT * FROM inventory_categories WHERE id=?',
        (cid,)
    ).fetchone()

    if not categoria:
        con.close()
        flash('La categoría no existe.')
        return redirect('/inventory')

    articulos = cur.execute(
        "SELECT COUNT(*) c FROM inventory WHERE category=? AND active!='No'",
        (categoria['name'],)
    ).fetchone()['c']

    if articulos > 0:
        con.close()
        flash(
            f"No se puede eliminar la categoría {categoria['name']} porque tiene {articulos} artículo(s) cargado(s)."
        )
        return redirect('/inventory')

    cur.execute(
        'DELETE FROM inventory_categories WHERE id=?',
        (cid,)
    )

    con.commit()
    con.close()

    flash('Categoría eliminada correctamente.')
    return redirect('/inventory')

@app.route('/inventory/<int:iid>/delete',methods=['POST'])
@role_required('Admin')
def inventory_delete(iid):
    con=db(); cur=con.cursor()
    cur.execute("UPDATE inventory SET active='No' WHERE id=?",(iid,))
    con.commit(); con.close()
    return redirect('/inventory')

@app.route('/inventory/<int:iid>/edit',methods=['GET','POST'])
@role_required('Admin','Caja')
def inventory_edit(iid):
    con=db(); cur=con.cursor()
    item=cur.execute('SELECT * FROM inventory WHERE id=?',(iid,)).fetchone()
    if request.method=='POST':
        cur.execute('UPDATE inventory SET category=?, item=?, detail=?, retail_price=?, wholesale_price=?, stock_qty=?, min_stock=? WHERE id=?',
                    (request.form.get('category'),request.form.get('item'),request.form.get('detail'),money(request.form.get('retail_price')),money(request.form.get('wholesale_price')),money(request.form.get('stock_qty')),money(request.form.get('min_stock')),iid))
        con.commit(); con.close(); return redirect('/inventory')
    con.close(); return render_template('inventory_edit.html',item=item)

@app.route('/api/inventory/<int:iid>')
@login_required
def api_inventory(iid):
    con=db(); r=con.execute('SELECT * FROM inventory WHERE id=?',(iid,)).fetchone(); con.close()
    return jsonify(dict(r) if r else {})


@app.route('/api/inventory/code/<string:code>')
@login_required
def api_inventory_code(code):
    con = db()
    cur = con.cursor()

    cur.execute(
        'SELECT * FROM inventory WHERE UPPER(sku)=UPPER(%s)',
        (code.strip(),)
    )

    item = cur.fetchone()
    con.close()

    if not item:
        return jsonify({})

    return jsonify({
        'id': item['id'],
        'code': item['sku'],
        'item': item['item'],
        'retail_price': float(item['retail_price'] or 0),
        'wholesale_price': float(item['wholesale_price'] or 0)
    })

@app.route('/orders')
@login_required
def orders():
    q=(request.args.get('q') or '').strip()
    status=(request.args.get('status') or '').strip()
    delivery_date=(request.args.get('delivery_date') or '').strip()
    order_by=(request.args.get('order_by') or 'id_desc').strip()

    con=db()

    where=["status!='Entregado'", "document_type='Pedido/Factura'"]
    params=[]

    if q:
        where.append("(code LIKE ? OR client_name LIKE ?)")
        params.extend([f'%{q}%',f'%{q}%'])

    if status:
        where.append("status=?")
        params.append(status)

    if delivery_date:
        where.append("date_delivery=?")
        params.append(delivery_date)

    sql="SELECT * FROM orders WHERE " + " AND ".join(where)

    if order_by == 'delivery_asc':
        sql += " ORDER BY date_delivery ASC, id DESC"
    elif order_by == 'delivery_desc':
        sql += " ORDER BY date_delivery DESC, id DESC"
    else:
        sql += " ORDER BY id DESC"

    rows=con.execute(sql,tuple(params)).fetchall()

    for r in rows:

                # Saldo real para pedidos de Egresaditos
        if r.get('order_module') == 'Egresaditos':
            payment_row = con.execute(
                '''
                SELECT COALESCE(SUM(amount), 0) AS total_paid
                FROM egresaditos_payments
                WHERE order_id=?
                ''',
                (r['id'],)
            ).fetchone()

            total_paid = float(payment_row['total_paid'] or 0)
            total_order = float(r.get('total') or 0)

            r['deposit'] = total_paid
            r['balance'] = max(total_order - total_paid, 0)
            
        r['days_finished'] = None
        
        try:

            if r.get('finished_at'):

               finished = datetime.datetime.strptime(
                   str(r['finished_at'])[:19],
                   '%Y-%m-%d %H:%M:%S'
               )

               r['days_finished'] = (
                   datetime.datetime.now() - finished
               ).days
                
               if r['days_finished'] > 7:

                   weeks_late = (r['days_finished'] - 1) // 7
                   
                   r['late_fee'] = (
                       float(r.get('balance') or 0)
                       * 0.10
                       * weeks_late
                   )
                   r['total_due_today'] = (
                       float(r.get('balance') or 0)
                       + float(r.get('late_fee') or 0)
                   )

        except Exception as e:
            print("ERROR days_finished:", e)

    current_month=today()[:7]

    calendar_orders=con.execute(
        '''
        SELECT code, client_name, date_delivery, status
        FROM orders
        WHERE substr(date_delivery,1,7)=?
        AND status!='Entregado'
        AND document_type='Pedido/Factura'
        ORDER BY date_delivery ASC
        ''',
        (current_month,)
    ).fetchall()

    calendar_days={}

    for o in calendar_orders:
        d=o['date_delivery']
        if d:
            calendar_days.setdefault(d,[]).append(o)

    con.close()

    return render_template(
        'orders.html',
        rows=rows,
        filter_name='Todos los pedidos',
        q=q,
        status=status,
        delivery_date=delivery_date,
        order_by=order_by,
        current_month=current_month,
        calendar_days=calendar_days
    )


@app.route('/presupuestos')
@login_required
def presupuestos():

    q=(request.args.get('q') or '').strip()

    con=db()

    if q:
        rows=con.execute(
            """
            SELECT *
            FROM orders
            WHERE document_type='Presupuesto'
            AND (code LIKE ? OR client_name LIKE ?)
            ORDER BY id DESC
            """,
            (f'%{q}%',f'%{q}%')
        ).fetchall()

    else:
        rows=con.execute(
            """
            SELECT *
            FROM orders
            WHERE document_type='Presupuesto'
            ORDER BY id DESC
            """
        ).fetchall()

    con.close()

    return render_template(
        'presupuestos.html',
        rows=rows,
        q=q
    )


@app.route('/presupuestos/<int:oid>/convert', methods=['POST'])
@login_required
def convert_presupuesto(oid):

    con=db()

    con.execute(
        """
        UPDATE orders
        SET document_type='Pedido/Factura'
        WHERE id=?
        """,
        (oid,)
    )

    con.commit()
    con.close()

    return redirect('/orders')
    
@app.route('/orders/new/general',methods=['GET','POST'])
@login_required
def new_general():
    con=db(); cur=con.cursor(); inv=cur.execute("SELECT * FROM inventory WHERE active='Sí' ORDER BY category,item").fetchall()
    if request.method=='POST':
        doc=request.form.get('document_type'); subtotal=0; rows=[]
        for i in range(1,16):
            inv_id=request.form.get(f'inv_id_{i}') or None
            product=request.form.get(f'product_{i}') or ''
            detail=request.form.get(f'detail_{i}') or ''
            qty=money(request.form.get(f'qty_{i}'))
            price=money(request.form.get(f'price_{i}'))
            if product and qty>0:
                st=qty*price; subtotal+=st; rows.append((inv_id,product,detail,qty,price,st))
        oid,code=common_order_insert(cur,doc,'General',subtotal,{})
        for row in rows:
            cur.execute('INSERT INTO general_items(order_id,inventory_id,product,detail,qty,unit_price,subtotal) VALUES(?,?,?,?,?,?,?)',(oid,*row))
        con.commit(); con.close()
        return redirect(f'/orders/{oid}')
    con.close()
    return render_template('new_general.html',inv=inv,today=today())

@app.route('/orders/new/indumentaria',methods=['GET','POST'])
@login_required
def new_indumentaria():
    articles=['Remera sola','Musculosa mujer','Musculosa hombre','Conjunto invierno','Conjunto verano','Chomba pique','Chomba algodon','Buzo full print','Buzo algodon','Campera algodon','Campera full print']
    sizes=['','XS','4','6','8','10','12','14','16','S','M','L','XL','XXL','XXXL']
    upper=['Manga derecha','Manga izquierda','Espalda superior','Espalda inferior','Espalda central','Frente izquierdo','Frente derecho','Frente central','Frente inferior','Hombro derecho','Hombro izquierdo']
    lower=['Frente derecho','Frente izquierdo','Espalda derecho','Espalda izquierdo']

    if request.method=='POST':
        con=db()
        cur=con.cursor()
        doc=request.form.get('document_type')

        subtotal=0
        item_rows=[]

        for i in range(1,int(request.form.get('item_count','1'))+1):
            article=request.form.get(f'article_{i}') or ''
            name=request.form.get(f'name_{i}') or ''
            number=request.form.get(f'numero_{i}') or ''
            upper_size=request.form.get(f'upper_{i}') or ''
            lower_size=request.form.get(f'lower_{i}') or ''
            price=money(request.form.get(f'price_{i}'))

            if article or name or number or upper_size or lower_size or price>0:
                subtotal+=price
                item_rows.append((article,name,number,upper_size,lower_size,price))

        oid,code=common_order_insert(
            cur,
            doc,
            'Indumentaria',
            subtotal,
            {
                'fabric_type':request.form.get('fabric_type'),
                'team_design_notes':request.form.get('team_design_notes')
            }
        )

        for row in item_rows:
            cur.execute(
                'INSERT INTO apparel_items(order_id,article,person_name,number,upper_size,lower_size,price) VALUES(?,?,?,?,?,?,?)',
                (oid,*row)
            )

        for i in range(1,int(request.form.get('sponsor_count','1'))+1):
            gp=request.form.get(f'sponsor_part_{i}') or ''
            loc=request.form.get(f'sponsor_location_{i}') or ''
            sp=request.form.get(f'sponsor_name_{i}') or ''
            note=request.form.get(f'sponsor_note_{i}') or ''

            if loc or sp:
                cur.execute(
                    'INSERT INTO apparel_sponsors(order_id,garment_part,location,sponsor_name,note) VALUES(?,?,?,?,?)',
                    (oid,gp,loc,sp,note)
                )

        con.commit()
        con.close()

        return redirect(f'/orders/{oid}')

    return render_template(
        'new_indumentaria.html',
        today=today(),
        articles=articles,
        sizes=sizes,
        upper_locations=upper,
        lower_locations=lower
    )


@app.route('/orders/new/egresaditos', methods=['GET', 'POST'])
@login_required
def new_egresaditos():

    if request.method == 'POST':

        con = db()
        cur = con.cursor()

        try:
            doc = request.form.get('document_type') or 'Pedido/Factura'

            school_name = request.form.get('school_name') or ''
            course = request.form.get('course') or ''
            combo_name = request.form.get('combo_name') or ''
            promotion = request.form.get('promotion') or ''
            general_notes = request.form.get('general_notes') or ''

            price_per_student = money(
                request.form.get('price_per_student')
            )

            reservation_plan = money(
                request.form.get('reservation_amount')
            )

            installment_count = int(
                request.form.get('installment_count') or 1
            )

            student_count = int(
                request.form.get('student_count') or 1
            )

            # ==========================================
            # PRIMERO LEEMOS TODOS LOS ALUMNOS
            # ==========================================

            students = []
            subtotal = 0

            for i in range(1, student_count + 1):

                student_name = (
                    request.form.get(f'student_name_{i}') or ''
                ).strip()

                garment_name = (
                    request.form.get(f'garment_name_{i}') or ''
                ).strip()

                printed_name = (
                    request.form.get(f'printed_name_{i}') or ''
                ).strip()

                shirt_size = (
                    request.form.get(f'shirt_size_{i}') or ''
                ).strip()

                jacket_size = (
                    request.form.get(f'jacket_size_{i}') or ''
                ).strip()

                detail = (
                    request.form.get(f'detail_{i}') or ''
                ).strip()

                payment_type = (
                    request.form.get(f'payment_type_{i}')
                    or 'installments'
                )

                # Si no hay nombre, no cargamos esa fila
                if not student_name:
                    continue

                normal_price = price_per_student

                # CONTADO = 5% DESCUENTO AUTOMATICO
                if payment_type == 'cash':
                    final_price = round(normal_price * 0.95, 2)
                else:
                    final_price = normal_price

                subtotal += final_price

                reservation_paid = money(
                    request.form.get(f'reservation_{i}')
                )

                installments_paid = []

                # Leer las cuotas según la cantidad configurada para este pedido.
                # Si el formulario todavía no tiene un campo para alguna cuota,
                # se toma como 0 sin interrumpir la creación del pedido.
                for cuota in range(1, installment_count + 1):
                    amount = money(
                        request.form.get(f'installment_{cuota}_{i}')
                    )
                    installments_paid.append(amount)

                students.append({
                    'student_name': student_name,
                    'garment_name': garment_name,
                    'printed_name': printed_name,
                    'shirt_size': shirt_size,
                    'jacket_size': jacket_size,
                    'detail': detail,
                    'payment_type': payment_type,
                    'normal_price': normal_price,
                    'final_price': final_price,
                    'reservation_plan': reservation_plan,
                    'reservation_paid': reservation_paid,
                    'installments_paid': installments_paid
                })

            if not students:
                raise Exception(
                    'Debe cargar al menos un alumno.'
                )

            # ==========================================
            # CREAR PEDIDO PRINCIPAL
            # ==========================================
            #
            # IMPORTANTE:
            # No usamos la seña general del common_fields.
            # Los pagos se controlan por alumno.
            #

            original_deposit = request.form.get('deposit')

            # Evitamos que common_order_insert registre
            # una seña general duplicada.
            if 'deposit' in request.form:
                pass

            extra = {
                'school_name': school_name,
                'course': course,
                'combo_name': combo_name,
                'promotion': promotion,
                'general_notes': general_notes,
                'price_per_student': price_per_student,
                'reservation_amount': reservation_plan,
                'installment_count': installment_count
            }

            # Guardamos temporalmente deposit en 0
            # usando una copia del formulario no es posible,
            # por eso creamos el pedido normalmente y luego
            # corregimos depósito/saldo.

            oid, code = common_order_insert(
                cur,
                doc,
                'Egresaditos',
                subtotal,
                extra
            )

            # ==========================================
            # CORREGIR PEDIDO PRINCIPAL
            # ==========================================

            # El saldo general será recalculado según
            # los pagos reales de cada alumno.

            total_paid_order = 0

            # ==========================================
            # GUARDAR ALUMNOS
            # ==========================================

            for student in students:

                cur.execute(
                    """
                    INSERT INTO egresaditos_students(
                        order_id,
                        student_name,
                        garment_name,
                        printed_name,
                        shirt_size,
                        jacket_size,
                        detail,
                        payment_type,
                        normal_price,
                        final_price,
                        reservation_plan
                    )
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    RETURNING id
                    """,
                    (
                        oid,
                        student['student_name'],
                        student['garment_name'],
                        student['printed_name'],
                        student['shirt_size'],
                        student['jacket_size'],
                        student['detail'],
                        student['payment_type'],
                        student['normal_price'],
                        student['final_price'],
                        student['reservation_plan']
                    )
                )

                student_row = cur.fetchone()

                if isinstance(student_row, dict):
                    student_id = student_row['id']
                else:
                    student_id = student_row[0]

                # ======================================
                # RESERVA PAGADA
                # ======================================

                reservation_paid = student['reservation_paid']

                if reservation_paid > 0:

                    cur.execute(
                        """
                        INSERT INTO egresaditos_payments(
                            order_id,
                            student_id,
                            payment_type,
                            installment_number,
                            amount,
                            payment_date,
                            payment_method,
                            note
                        )
                        VALUES(%s,%s,%s,%s,%s,%s,%s,%s)
                        """,
                        (
                            oid,
                            student_id,
                            'Reserva',
                            0,
                            reservation_paid,
                            today(),
                            request.form.get('payment_method') or 'Efectivo',
                            'Reserva / Seña'
                        )
                    )

                    total_paid_order += reservation_paid

                # ======================================
                # CUOTAS PAGADAS
                # ======================================

                for cuota in range(1, installment_count + 1):

                    amount = student['installments_paid'][cuota - 1]

                    if amount > 0:

                        cur.execute(
                            """
                            INSERT INTO egresaditos_payments(
                                order_id,
                                student_id,
                                payment_type,
                                installment_number,
                                amount,
                                payment_date,
                                payment_method,
                                note
                            )
                            VALUES(%s,%s,%s,%s,%s,%s,%s,%s)
                            """,
                            (
                                oid,
                                student_id,
                                'Cuota',
                                cuota,
                                amount,
                                today(),
                                request.form.get('payment_method') or 'Efectivo',
                                f'Cuota {cuota}'
                            )
                        )

                        total_paid_order += amount

            # ==========================================
            # GUARDAR VENCIMIENTOS
            # ==========================================

            for cuota in range(1, installment_count + 1):

                due_date = request.form.get(
                    f'due_date_{cuota}'
                )

                cur.execute(
                    """
                    INSERT INTO egresaditos_installments(
                        order_id,
                        installment_number,
                        due_date
                    )
                    VALUES(%s,%s,%s)
                    """,
                    (
                        oid,
                        cuota,
                        due_date or ''
                    )
                )

            # ==========================================
            # ACTUALIZAR TOTAL Y SALDO DEL PEDIDO
            # ==========================================

            balance = max(
                0,
                subtotal - total_paid_order
            )

            cur.execute(
                """
                UPDATE orders
                SET subtotal=%s,
                    total=%s,
                    deposit=%s,
                    balance=%s
                WHERE id=%s
                """,
                (
                    subtotal,
                    subtotal,
                    total_paid_order,
                    balance,
                    oid
                )
            )

            con.commit()
            con.close()

            return redirect(f'/orders/{oid}')

        except Exception as e:

            con.close()

            print(
                'ERROR GUARDANDO EGRESADITOS:',
                e
            )

            return (
                'Error guardando pedido de Egresaditos: '
                + str(e),
                500
            )

    return render_template(
        'new_egresaditos.html',
        today=today()
    )


@app.route('/orders/new/egresados',methods=['GET','POST'])
@login_required
def new_egresados():
    cap_sizes=['','50cm','52cm','54cm','56cm','58cm','60cm','62cm','64cm']
    stole_sizes=['','65cm','75cm','85cm','95cm']
    toga_sizes=['','XS','S','M','L','XL','XXL','XXXL','Talle único']
    if request.method=='POST':
        con=db(); cur=con.cursor(); doc=request.form.get('document_type')
        subtotal=0; rows=[]
        count=int(request.form.get('item_count','1'))
        for i in range(1,count+1):
            name=request.form.get(f'name_{i}') or ''
            cap=request.form.get(f'cap_{i}') or ''
            stole=request.form.get(f'stole_{i}') or ''
            toga=request.form.get(f'toga_{i}') or ''
            note=request.form.get(f'note_{i}') or ''
            price=money(request.form.get(f'price_{i}'))
            if name or cap or stole or toga or note or price>0:
                subtotal+=price
                rows.append((name,cap,stole,toga,note,price))
        oid,code=common_order_insert(cur,doc,'Birretes/Estolas',subtotal,{'school_name':request.form.get('school_name'), 'school_grade':request.form.get('school_grade')})
        for row in rows:
            cur.execute('INSERT INTO grad_items(order_id,person_name,cap_size,stole_size,toga_size,note,price) VALUES(?,?,?,?,?,?,?)',(oid,*row))
        con.commit(); con.close(); return redirect(f'/orders/{oid}')
    return render_template('new_egresados.html',today=today(),cap_sizes=cap_sizes,stole_sizes=stole_sizes,toga_sizes=toga_sizes)

@app.route('/orders/<int:oid>/roster-link', methods=['POST'])
@login_required
def create_grad_roster_link(oid):
    con = db()
    cur = con.cursor()
    order = cur.execute("SELECT id, order_module FROM orders WHERE id=?", (oid,)).fetchone()
    if not order or order['order_module'] != 'Birretes/Estolas':
        con.close()
        flash('Este enlace está disponible solamente para pedidos de Birretes/Estolas.')
        return redirect('/orders')
    existing = cur.execute('SELECT id, token FROM grad_rosters WHERE order_id=?', (oid,)).fetchone()
    if existing:
        token = existing['token']
    else:
        token = secrets.token_urlsafe(32)
        cur.execute('INSERT INTO grad_rosters(order_id, token) VALUES(?,?)', (oid, token))
        roster_id = cur.execute('SELECT id FROM grad_rosters WHERE order_id=?', (oid,)).fetchone()['id']
        # Pasar al enlace los alumnos ya cargados manualmente, conservando precios y talles.
        old_students = cur.execute('SELECT person_name, note, cap_size, stole_size, toga_size, price FROM grad_items WHERE order_id=? ORDER BY id', (oid,)).fetchall()
        for pos, student in enumerate(old_students, start=1):
            cur.execute('''INSERT INTO grad_roster_students
                (roster_id, student_name, article_name, cap_size, stole_size, toga_size, observations, price, position)
                VALUES(?,?,?,?,?,?,?,?,?)''',
                (roster_id, student['person_name'] or '', student['note'] or '', student['cap_size'] or '',
                 student['stole_size'] or '', student['toga_size'] or '', '', money(student['price']), pos))
        con.commit()
    con.close()
    flash('Enlace de alumnos listo. Podés copiarlo desde la ficha del pedido.')
    return redirect(url_for('view_order', oid=oid))


@app.route('/lista-alumnos/<token>', methods=['GET', 'POST'])
def public_grad_roster(token):
    con = db()
    cur = con.cursor()
    roster = cur.execute(
        "SELECT r.*, o.code FROM grad_rosters r JOIN orders o ON o.id=r.order_id WHERE r.token=? AND o.order_module=?",
        (token, 'Birretes/Estolas')
    ).fetchone()
    if not roster:
        con.close()
        return render_template('grad_roster_invalid.html'), 404

    if request.method == 'POST':
        responsible = (request.form.get('responsible_name') or '').strip()
        institution = (request.form.get('institution_name') or '').strip()
        course = (request.form.get('course_name') or '').strip()
        roster_fields = {}
        for field in ('birrete_type', 'birrete_font', 'estola_font', 'birrete_color',
                      'estola_color', 'birrete_text_color', 'estola_text_color',
                      'birrete_text', 'estola_text'):
            roster_fields[field] = (request.form.get(field, roster[field] or '') or '').strip()
        names = request.form.getlist('student_name')
        articles = request.form.getlist('article_name')
        cap_sizes = request.form.getlist('cap_size')
        stole_sizes = request.form.getlist('stole_size')
        toga_sizes = request.form.getlist('toga_size')
        observations = request.form.getlist('observations')
        students = []
        for i, raw_name in enumerate(names):
            name = (raw_name or '').strip()
            if not name:
                continue
            getval = lambda values: (values[i] or '').strip() if i < len(values) else ''
            students.append((name, getval(articles), getval(cap_sizes), getval(stole_sizes), getval(toga_sizes), getval(observations)))

        if not responsible or not institution or not course or not students:
            con.close()
            flash('Completá responsable, institución, curso y al menos un alumno con apellido y nombre.')
            return redirect(url_for('public_grad_roster', token=token))

        cur.execute('''UPDATE grad_rosters SET responsible_name=?, institution_name=?, course_name=?,
            birrete_type=?, birrete_font=?, estola_font=?, birrete_color=?, estola_color=?,
            birrete_text_color=?, estola_text_color=?, birrete_text=?, estola_text=?, submitted_at=? WHERE id=?''',
            (responsible, institution, course, roster_fields['birrete_type'], roster_fields['birrete_font'],
             roster_fields['estola_font'], roster_fields['birrete_color'], roster_fields['estola_color'],
             roster_fields['birrete_text_color'], roster_fields['estola_text_color'], roster_fields['birrete_text'],
             roster_fields['estola_text'], now(), roster['id']))
        # El enlace público solo permite cambiar nombres. Conservar datos internos y precios existentes.
        previous = cur.execute('SELECT * FROM grad_roster_students WHERE roster_id=? ORDER BY position, id',
                               (roster['id'],)).fetchall()
        by_name = {}
        for old_student in previous:
            key = (old_student['student_name'] or '').strip().casefold()
            if key and key not in by_name:
                by_name[key] = old_student
        cur.execute('DELETE FROM grad_roster_students WHERE roster_id=?', (roster['id'],))
        for pos, student in enumerate(students, start=1):
            name = student[0]
            old_student = by_name.get(name.casefold())
            if old_student is None and pos <= len(previous):
                old_student = previous[pos - 1]
            if old_student is not None:
                article_name = old_student['article_name'] or ''
                cap_size = old_student['cap_size'] or ''
                stole_size = old_student['stole_size'] or ''
                toga_size = old_student['toga_size'] or ''
                obs = old_student['observations'] or ''
                price = money(old_student.get('price'))
            else:
                article_name = cap_size = stole_size = toga_size = obs = ''
                price = 0
            cur.execute('''INSERT INTO grad_roster_students
                (roster_id, student_name, article_name, cap_size, stole_size, toga_size, observations, price, position)
                VALUES(?,?,?,?,?,?,?,?,?)''',
                (roster['id'], name, article_name, cap_size, stole_size, toga_size, obs, price, pos))
        con.commit()
        con.close()
        return render_template('grad_roster_success.html', code=roster['code'])

    existing_students = cur.execute(
        'SELECT * FROM grad_roster_students WHERE roster_id=? ORDER BY position, id', (roster['id'],)
    ).fetchall()
    con.close()
    return render_template('public_grad_roster.html', roster=roster, existing_students=existing_students)


@app.route('/orders/<int:oid>/roster-print')
@login_required
def print_grad_roster(oid):
    con = db()
    roster = con.execute('SELECT * FROM grad_rosters WHERE order_id=?', (oid,)).fetchone()
    if not roster:
        con.close()
        flash('Todavía no se generó el enlace de la lista de alumnos.')
        return redirect(url_for('view_order', oid=oid))
    students = con.execute('SELECT * FROM grad_roster_students WHERE roster_id=? ORDER BY position, id', (roster['id'],)).fetchall()
    order = con.execute('SELECT * FROM orders WHERE id=?', (oid,)).fetchone()
    con.close()
    return render_template('print_grad_roster.html', order=order, roster=roster, students=students)


@app.route('/orders/<int:oid>')
@login_required
def view_order(oid):
    con = db()

    order = con.execute(
        'SELECT * FROM orders WHERE id=?',
        (oid,)
    ).fetchone()

    if not order:
        con.close()
        return redirect('/orders')

    general = con.execute(
        'SELECT * FROM general_items WHERE order_id=?',
        (oid,)
    ).fetchall()

    apparel = con.execute(
        'SELECT * FROM apparel_items WHERE order_id=?',
        (oid,)
    ).fetchall()

    sponsors = con.execute(
        'SELECT * FROM apparel_sponsors WHERE order_id=?',
        (oid,)
    ).fetchall()

    grads = con.execute(
        'SELECT * FROM grad_items WHERE order_id=?',
        (oid,)
    ).fetchall()

    roster = con.execute('SELECT * FROM grad_rosters WHERE order_id=?', (oid,)).fetchone()
    roster_students = []
    if roster:
        roster_students = con.execute(
            'SELECT * FROM grad_roster_students WHERE roster_id=? ORDER BY position, id',
            (roster['id'],)
        ).fetchall()

    # Compatibilidad con las plantillas que todavía leen la variable "grads".
    # La lista actual de Birretes/Estolas está guardada en grad_roster_students.
    if order['order_module'] == 'Birretes/Estolas' and roster_students:
        grads = [
            {
                'id': student['id'],
                'person_name': student['student_name'] or '',
                'note': student['article_name'] or '',
                'cap_size': student['cap_size'] or '',
                'stole_size': student['stole_size'] or '',
                'toga_size': student['toga_size'] or '',
                'observations': student['observations'] or '',
                'price': money(student.get('price')),
            }
            for student in roster_students
        ]

    # Datos especiales para comprobante de Egresaditos
    students = []
    egresaditos_payments = []

    if order['order_module'] == 'Egresaditos':

        students = con.execute(
            '''
            SELECT *
            FROM egresaditos_students
            WHERE order_id=?
            ORDER BY id
            ''',
            (oid,)
        ).fetchall()

        egresaditos_payments = con.execute(
            '''
            SELECT *
            FROM egresaditos_payments
            WHERE order_id=?
            ORDER BY id
            ''',
            (oid,)
        ).fetchall()

    con.close()

    return render_template(
        'order_view.html',
        order=order,
        general=general,
        apparel=apparel,
        sponsors=sponsors,
        grads=grads,
        students=students,
        egresaditos_payments=egresaditos_payments,
        roster=roster,
        roster_students=roster_students,
        roster_public_url=(request.url_root.rstrip('/') + url_for('public_grad_roster', token=roster['token'])) if roster else None
    )
    
@app.route('/orders/<int:oid>/edit', methods=['GET', 'POST'])
@login_required
def edit_order(oid):
    con = db()
    cur = con.cursor()
    order = cur.execute('SELECT * FROM orders WHERE id=?', (oid,)).fetchone()
    if not order:
        con.close()
        flash('Pedido no encontrado.')
        return redirect('/orders')

    module = order['order_module']

    # Compatibilidad con pedidos antiguos de Birretes/Estolas creados antes
    # de que existiera la nómina por enlace. Se crea la ficha de nómina y se
    # trasladan los alumnos antiguos sin borrar sus datos ni sus precios.
    if module == 'Birretes/Estolas':
        legacy_roster = cur.execute(
            'SELECT * FROM grad_rosters WHERE order_id=?', (oid,)
        ).fetchone()
        if not legacy_roster:
            token = secrets.token_urlsafe(32)
            cur.execute(
                'INSERT INTO grad_rosters(order_id, token) VALUES(?,?)',
                (oid, token)
            )
            legacy_roster = cur.execute(
                'SELECT * FROM grad_rosters WHERE order_id=?', (oid,)
            ).fetchone()
            old_students = cur.execute(
                'SELECT * FROM grad_items WHERE order_id=? ORDER BY id', (oid,)
            ).fetchall()
            for position, old_student in enumerate(old_students, start=1):
                old_name = (old_student['person_name'] or '').strip()
                old_note = (old_student['note'] or '').strip()
                # No inventar nombres: si el registro antiguo no tiene nombre,
                # conservar la descripción como artículo para poder editarlo.
                student_name = old_name or old_note or f'Alumno {position}'
                cur.execute('''INSERT INTO grad_roster_students
                    (roster_id, student_name, article_name, cap_size, stole_size,
                     toga_size, observations, price, position)
                    VALUES(?,?,?,?,?,?,?,?,?)''', (
                    legacy_roster['id'], student_name, old_note,
                    old_student['cap_size'] or '', old_student['stole_size'] or '',
                    old_student['toga_size'] or '', '', money(old_student['price']), position
                ))
            con.commit()

    if request.method == 'POST':
        new_status = request.form.get('status')
        finished_at = order['finished_at'] if 'finished_at' in order.keys() else None
        if new_status == 'Terminado' and not finished_at:
            finished_at = now()
        elif new_status != 'Terminado':
            finished_at = None

        subtotal = 0.0
        item_rows = []
        roster = None
        roster_students = []

        if module == 'Birretes/Estolas':
            roster = cur.execute('SELECT * FROM grad_rosters WHERE order_id=?', (oid,)).fetchone()
            if roster:
                # Guardar personalización general del pedido.
                cur.execute('''UPDATE grad_rosters SET
                    responsible_name=?, institution_name=?, course_name=?,
                    birrete_type=?, birrete_font=?, estola_font=?,
                    birrete_color=?, estola_color=?, birrete_text_color=?,
                    estola_text_color=?, birrete_text=?, estola_text=?
                    WHERE id=?''', (
                    request.form.get('responsible_name', roster['responsible_name'] or ''),
                    request.form.get('institution_name', roster['institution_name'] or ''),
                    request.form.get('course_name', roster['course_name'] or ''),
                    request.form.get('birrete_type', roster['birrete_type'] or ''),
                    request.form.get('birrete_font', roster['birrete_font'] or ''),
                    request.form.get('estola_font', roster['estola_font'] or ''),
                    request.form.get('birrete_color', roster['birrete_color'] or ''),
                    request.form.get('estola_color', roster['estola_color'] or ''),
                    request.form.get('birrete_text_color', roster['birrete_text_color'] or ''),
                    request.form.get('estola_text_color', roster['estola_text_color'] or ''),
                    request.form.get('birrete_text', roster['birrete_text'] or ''),
                    request.form.get('estola_text', roster['estola_text'] or ''),
                    roster['id']))

                try:
                    student_count = max(0, min(1000, int(request.form.get('roster_student_count', '0'))))
                except (TypeError, ValueError):
                    student_count = 0

                for i in range(1, student_count + 1):
                    student_name = (request.form.get(f'roster_student_name_{i}') or '').strip()
                    article_name = (request.form.get(f'roster_article_name_{i}') or '').strip()
                    cap_size = (request.form.get(f'roster_cap_size_{i}') or '').strip()
                    stole_size = (request.form.get(f'roster_stole_size_{i}') or '').strip()
                    toga_size = (request.form.get(f'roster_toga_size_{i}') or '').strip()
                    observations = (request.form.get(f'roster_observations_{i}') or '').strip()
                    price = money(request.form.get(f'roster_price_{i}'))
                    if not any([student_name, article_name, cap_size, stole_size, toga_size, observations, price]):
                        continue
                    if not student_name:
                        student_name = article_name or f'Alumno {i}'
                    subtotal += price
                    roster_students.append((student_name, article_name, cap_size, stole_size, toga_size, observations, price))

                # Reemplazar la lista completa con los datos editados, incluyendo precio por alumno.
                cur.execute('DELETE FROM grad_roster_students WHERE roster_id=?', (roster['id'],))
                for position, student in enumerate(roster_students, start=1):
                    cur.execute('''INSERT INTO grad_roster_students
                        (roster_id, student_name, article_name, cap_size, stole_size, toga_size, observations, price, position)
                        VALUES(?,?,?,?,?,?,?,?,?)''', (roster['id'], *student, position))
            else:
                # Pedido manual sin enlace: permitir editar y agregar alumnos desde esta pantalla.
                try:
                    count = max(0, min(1000, int(request.form.get('item_count', '1'))))
                except (TypeError, ValueError):
                    count = 1
                for i in range(1, count + 1):
                    article = (request.form.get(f'article_{i}') or '').strip()
                    name = (request.form.get(f'name_{i}') or '').strip()
                    cap_size = (request.form.get(f'upper_{i}') or '').strip()
                    stole_size = (request.form.get(f'lower_{i}') or '').strip()
                    toga_size = (request.form.get(f'toga_size_{i}') or '').strip()
                    price = money(request.form.get(f'price_{i}'))
                    if any([article, name, cap_size, stole_size, toga_size, price > 0]):
                        subtotal += price
                        item_rows.append((article, name, '', cap_size, stole_size, toga_size, price))

        else:
            try:
                count = max(0, min(1000, int(request.form.get('item_count', '1'))))
            except (TypeError, ValueError):
                count = 1
            for i in range(1, count + 1):
                article = request.form.get(f'article_{i}') or ''
                name = request.form.get(f'name_{i}') or ''
                number = request.form.get(f'numero_{i}') or ''
                upper_size = request.form.get(f'upper_{i}') or ''
                lower_size = request.form.get(f'lower_{i}') or ''
                toga_size = request.form.get(f'toga_size_{i}') or ''
                qty = money(request.form.get(f'qty_{i}')) or 1
                price = money(request.form.get(f'price_{i}'))
                if not any([article, name, number, upper_size, lower_size, toga_size, price > 0]):
                    continue
                if module == 'General':
                    line_subtotal = qty * price
                    subtotal += line_subtotal
                    item_rows.append((article, name, qty, price, line_subtotal))
                else:
                    subtotal += price
                    item_rows.append((article, name, number, upper_size, lower_size, toga_size, price))

        discount = money(request.form.get('discount'))
        total = max(0, subtotal - discount)
        deposit = money(request.form.get('deposit'))
        balance = max(0, total - deposit)

        cur.execute('''UPDATE orders SET
            client_name=?, client_phone=?, client_address=?, client_dni_cuit=?, date_delivery=?, status=?,
            receptionist=?, client_notes=?, school_name=?, school_grade=?, fabric_type=?,
            team_design_notes=?, discount=?, subtotal=?, total=?, deposit=?, balance=?,
            payment_method=?, payment_note=?, finished_at=?
            WHERE id=?''', (
            request.form.get('client_name'), request.form.get('client_phone'),
            request.form.get('client_address'), request.form.get('client_dni_cuit'), request.form.get('date_delivery'), new_status,
            request.form.get('receptionist'), request.form.get('client_notes'),
            request.form.get('school_name'), request.form.get('school_grade'),
            request.form.get('fabric_type'), request.form.get('team_design_notes'),
            discount, subtotal, total, deposit, balance,
            request.form.get('payment_method'), request.form.get('payment_note'), finished_at, oid))

        if module == 'General':
            cur.execute('DELETE FROM general_items WHERE order_id=?', (oid,))
            for article, name, qty, price, line_subtotal in item_rows:
                cur.execute('''INSERT INTO general_items
                    (order_id, inventory_id, product, detail, qty, unit_price, subtotal)
                    VALUES(?,?,?,?,?,?,?)''', (oid, None, article, name, qty, price, line_subtotal))
        elif module == 'Indumentaria':
            cur.execute('DELETE FROM apparel_items WHERE order_id=?', (oid,))
            for article, name, number, upper_size, lower_size, toga_size, price in item_rows:
                cur.execute('''INSERT INTO apparel_items
                    (order_id, article, person_name, number, upper_size, lower_size, price)
                    VALUES(?,?,?,?,?,?,?)''', (oid, article, name, number, upper_size, lower_size, price))
        elif module == 'Birretes/Estolas' and not roster:
            cur.execute('DELETE FROM grad_items WHERE order_id=?', (oid,))
            for article, name, number, cap_size, stole_size, toga_size, price in item_rows:
                cur.execute('''INSERT INTO grad_items
                    (order_id, person_name, cap_size, stole_size, toga_size, note, price)
                    VALUES(?,?,?,?,?,?,?)''', (oid, name, cap_size, stole_size, toga_size, article, price))

        con.commit()
        con.close()
        return redirect(f'/orders/{oid}')

    items = []
    roster = None
    roster_students = []

    if module == 'General':
        items = cur.execute('''SELECT product AS article, detail AS person_name,
            qty, unit_price AS price, subtotal FROM general_items WHERE order_id=? ORDER BY id''', (oid,)).fetchall()
    elif module == 'Indumentaria':
        items = cur.execute('''SELECT article, person_name, number, upper_size, lower_size, price
            FROM apparel_items WHERE order_id=? ORDER BY id''', (oid,)).fetchall()
    elif module == 'Birretes/Estolas':
        roster = cur.execute('SELECT * FROM grad_rosters WHERE order_id=?', (oid,)).fetchone()
        if roster:
            roster_students = cur.execute('''SELECT * FROM grad_roster_students
                WHERE roster_id=? ORDER BY position, id''', (roster['id'],)).fetchall()
            # Compatibilidad: si hay artículos antiguos y todavía no se cargó lista, no los borramos.
        else:
            items = cur.execute('''SELECT note AS article, person_name,
                cap_size AS upper_size, stole_size AS lower_size, toga_size, price
                FROM grad_items WHERE order_id=? ORDER BY id''', (oid,)).fetchall()
    elif module == 'Egresaditos':
        students = cur.execute('SELECT * FROM egresaditos_students WHERE order_id=? ORDER BY id', (oid,)).fetchall()
        installments = cur.execute('SELECT * FROM egresaditos_installments WHERE order_id=? ORDER BY installment_number', (oid,)).fetchall()
        payments = cur.execute('SELECT * FROM egresaditos_payments WHERE order_id=? ORDER BY id', (oid,)).fetchall()
        con.close()
        return render_template('edit_egresaditos.html', order=order, students=students, installments=installments, payments=payments)

    con.close()
    return render_template('edit_order.html', order=order, items=items, roster=roster, roster_students=roster_students)


@app.route('/egresaditos/<int:oid>/installments/edit', methods=['POST'])
@login_required
def egresaditos_edit_installments(oid):
    """Corrige cuotas y vencimientos sin tocar alumnos ni pagos."""
    con = db()
    cur = con.cursor()
    try:
        order = cur.execute(
            "SELECT * FROM orders WHERE id=? AND order_module=?",
            (oid, 'Egresaditos')
        ).fetchone()
        if not order:
            con.close()
            flash('No se encontró el pedido de egresaditos.')
            return redirect('/orders')

        try:
            new_count = int(request.form.get('installment_count', '0'))
        except (TypeError, ValueError):
            new_count = 0
        if new_count < 1 or new_count > 36:
            con.close()
            flash('La cantidad de cuotas debe ser entre 1 y 36.')
            return redirect(url_for('edit_order', oid=oid))

        existing = cur.execute(
            "SELECT installment_number, due_date FROM egresaditos_installments WHERE order_id=? ORDER BY installment_number",
            (oid,)
        ).fetchall()
        old_count = max([int(r['installment_number'] or 0) for r in existing] or [0])

        # No se permite quitar cuotas que tengan pagos asociados.
        if new_count < old_count:
            paid = cur.execute(
                "SELECT installment_number, COUNT(*) AS qty FROM egresaditos_payments WHERE order_id=? AND installment_number IS NOT NULL AND installment_number>? GROUP BY installment_number ORDER BY installment_number",
                (oid, new_count)
            ).fetchall()
            if paid:
                nums = ', '.join(str(r['installment_number']) for r in paid)
                con.close()
                flash('No se puede reducir a esa cantidad porque ya hay pagos registrados en las cuotas: ' + nums + '. Los pagos se conservaron.')
                return redirect(url_for('edit_order', oid=oid))

        # Actualiza fechas existentes y crea las cuotas que falten.
        for n in range(1, new_count + 1):
            due_date = (request.form.get(f'due_date_{n}') or '').strip()
            row = cur.execute(
                "SELECT id FROM egresaditos_installments WHERE order_id=? AND installment_number=?",
                (oid, n)
            ).fetchone()
            if row:
                cur.execute("UPDATE egresaditos_installments SET due_date=? WHERE id=?", (due_date, row['id']))
            else:
                cur.execute(
                    "INSERT INTO egresaditos_installments (order_id, installment_number, due_date) VALUES(?,?,?)",
                    (oid, n, due_date)
                )

        if new_count < old_count:
            cur.execute(
                "DELETE FROM egresaditos_installments WHERE order_id=? AND installment_number>?",
                (oid, new_count)
            )

        con.commit()
        con.close()
        flash('Cantidad de cuotas y vencimientos actualizados. Los alumnos, señas y pagos existentes se conservaron.')
        return redirect(url_for('edit_order', oid=oid))
    except Exception as e:
        try:
            con.conn.rollback()
        except Exception:
            pass
        try:
            con.close()
        except Exception:
            pass
        print('ERROR EDITANDO CUOTAS EGRESADITOS:', e)
        flash('No se pudieron actualizar las cuotas. No se guardaron cambios.')
        return redirect(url_for('edit_order', oid=oid))


@app.route('/egresaditos/<int:oid>/student/<int:student_id>/payment', methods=['POST'])
@login_required
def egresaditos_add_payment(oid, student_id):
    con = db()
    cur = con.cursor()

    try:
        payment_type = request.form.get('payment_type') or 'other'
        installment_number = request.form.get('installment_number')
        amount = money(request.form.get('amount'))
        payment_date = request.form.get('payment_date') or today()
        payment_method = request.form.get('payment_method') or ''
        note = request.form.get('note') or ''

        if installment_number in (None, '', '0'):
            installment_number = None
        else:
            installment_number = int(installment_number)

        if amount <= 0:
            con.close()
            return 'El importe del pago debe ser mayor a 0.', 400

        student = cur.execute(
            '''
            SELECT *
            FROM egresaditos_students
            WHERE id=? AND order_id=?
            ''',
            (student_id, oid)
        ).fetchone()

        if not student:
            con.close()
            return 'Alumno no encontrado.', 404

        cur.execute(
            '''
            INSERT INTO egresaditos_payments(
                order_id,
                student_id,
                payment_type,
                installment_number,
                amount,
                payment_date,
                payment_method,
                note
            )
            VALUES(?,?,?,?,?,?,?,?)
            ''',
            (
                oid,
                student_id,
                payment_type,
                installment_number,
                amount,
                payment_date,
                payment_method,
                note
            )
        )

        con.commit()
        con.close()

        return redirect(url_for('edit_order', oid=oid))

    except Exception as e:
        try:
            con.rollback()
        except Exception:
            pass

        try:
            con.close()
        except Exception:
            pass

        print('ERROR REGISTRANDO PAGO EGRESADITOS:', e)

        return 'Error registrando pago: ' + str(e), 500


# ==========================================================
# ELIMINAR ALUMNO EGRESADITOS
# Solo permite eliminar alumnos sin pagos registrados
# ==========================================================

@app.route(
    '/egresaditos/<int:oid>/student/<int:student_id>/delete',
    methods=['POST']
)
@login_required
def egresaditos_delete_student(oid, student_id):
    con = db()
    cur = con.cursor()

    try:
        # Verificar que el pedido exista y sea de Egresaditos
        order = cur.execute(
            '''
            SELECT id, order_module
            FROM orders
            WHERE id=?
            ''',
            (oid,)
        ).fetchone()

        if not order or order['order_module'] != 'Egresaditos':
            con.close()
            flash('El pedido no existe o no corresponde a Egresaditos.')
            return redirect('/orders')

        # Verificar que el alumno pertenezca al pedido
        student = cur.execute(
            '''
            SELECT id
            FROM egresaditos_students
            WHERE id=? AND order_id=?
            ''',
            (student_id, oid)
        ).fetchone()

        if not student:
            con.close()
            flash('No se encontró al alumno en este pedido.')
            return redirect(url_for('edit_order', oid=oid))

        # Verificar si el alumno tiene pagos registrados
        payment = cur.execute(
            '''
            SELECT COUNT(*) AS total
            FROM egresaditos_payments
            WHERE order_id=? AND student_id=?
            ''',
            (oid, student_id)
        ).fetchone()

        if payment and payment['total'] > 0:
            con.close()
            flash(
                'No se puede eliminar al alumno porque tiene pagos '
                'registrados. Revisá su cuenta y el historial de pagos.'
            )
            return redirect(url_for('edit_order', oid=oid))

        # Eliminar solamente al alumno sin pagos
        cur.execute(
            '''
            DELETE FROM egresaditos_students
            WHERE id=? AND order_id=?
            ''',
            (student_id, oid)
        )

        con.commit()
        con.close()

        flash('Alumno eliminado correctamente.')
        return redirect(url_for('edit_order', oid=oid))

    except Exception as e:
        try:
            con.rollback()
        except Exception:
            pass

        try:
            con.close()
        except Exception:
            pass

        print('ERROR ELIMINANDO ALUMNO EGRESADITOS:', e)

        flash('Ocurrió un error al intentar eliminar al alumno.')
        return redirect(url_for('edit_order', oid=oid))


# ==========================================================
# ELIMINAR PEDIDO COMPLETO
# ==========================================================

@app.route('/orders/<int:oid>/delete', methods=['POST'])
@login_required
def delete_order(oid):

    con = db()
    cur = con.cursor()

    # eliminar items generales
    cur.execute(
        'DELETE FROM general_items WHERE order_id=?',
        (oid,)
    )

    # eliminar items indumentaria
    cur.execute(
        'DELETE FROM apparel_items WHERE order_id=?',
        (oid,)
    )

    # eliminar sponsors
    cur.execute(
        'DELETE FROM apparel_sponsors WHERE order_id=?',
        (oid,)
    )

    # eliminar items egresados
    cur.execute(
        'DELETE FROM grad_items WHERE order_id=?',
        (oid,)
    )

    # eliminar pagos generales
    cur.execute(
        'DELETE FROM payments WHERE order_id=?',
        (oid,)
    )

    # eliminar movimientos de caja
    cur.execute(
        'DELETE FROM cash WHERE order_id=?',
        (oid,)
    )

    # eliminar pedido principal
    cur.execute(
        'DELETE FROM orders WHERE id=?',
        (oid,)
    )

    con.commit()
    con.close()

    return redirect('/orders')


# ==========================================================
# ACTUALIZAR ESTADO DEL PEDIDO
# ==========================================================

@app.route(
    '/egresaditos/<int:oid>/student/add',
    methods=['POST']
)
@login_required
def egresaditos_add_student(oid):
    con = db()
    cur = con.cursor()

    try:
        student_name = (
            request.form.get('student_name') or ''
        ).strip()

        garments = request.form.getlist('garments')
        printed_name = (request.form.get('printed_name') or '').strip()
        shirt_size = (request.form.get('shirt_size') or '').strip()
        jacket_size = (request.form.get('jacket_size') or '').strip()
        hoodie_size = (request.form.get('hoodie_size') or '').strip()
        detail = (request.form.get('detail') or '').strip()
        payment_type = request.form.get('payment_type') or ''
        final_price = money(request.form.get('final_price'))
        reservation_plan = money(
            request.form.get('reservation_plan')
        )

        allowed_garments = {
            'Chomba',
            'Campera',
            'Remera',
            'Conjunto completo',
            'Otra prenda'
        }

        if not student_name:
            con.close()
            flash('Ingresá el nombre y apellido del alumno.')
            return redirect(url_for('edit_order', oid=oid))

        if not garments or any(
            garment not in allowed_garments
            for garment in garments
        ):
            con.close()
            flash('Seleccioná al menos una prenda válida.')
            return redirect(url_for('edit_order', oid=oid))

        if payment_type not in ('cash', 'installment'):
            con.close()
            flash('Seleccioná contado o cuotas.')
            return redirect(url_for('edit_order', oid=oid))

        if final_price <= 0:
            con.close()
            flash('El precio final debe ser mayor a cero.')
            return redirect(url_for('edit_order', oid=oid))

        if reservation_plan < 0 or reservation_plan > final_price:
            con.close()
            flash(
                'La reserva debe estar entre cero y el precio final.'
            )
            return redirect(url_for('edit_order', oid=oid))

        order = cur.execute(
            '''
            SELECT id, order_module
            FROM orders
            WHERE id=?
            ''',
            (oid,)
        ).fetchone()

        if not order or order['order_module'] != 'Egresaditos':
            con.close()
            flash(
                'El pedido no existe o no corresponde a Egresaditos.'
            )
            return redirect('/orders')

        garment_name = ', '.join(garments)

        cur.execute(
            '''
            INSERT INTO egresaditos_students (
                order_id,
                student_name,
                garment_name,
                printed_name,
                shirt_size,
                jacket_size,
                hoodie_size,
                detail,
                payment_type,
                normal_price,
                final_price,
                reservation_plan
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''',
            (
                oid,
                student_name,
                garment_name,
                printed_name,
                shirt_size,
                jacket_size,
                hoodie_size,
                detail,
                payment_type,
                final_price,
                final_price,
                reservation_plan
            )
        )

        con.commit()
        con.close()

        flash('Alumno agregado correctamente.')
        return redirect(url_for('edit_order', oid=oid))

    except Exception as e:
        try:
            con.rollback()
        except Exception:
            pass

        try:
            con.close()
        except Exception:
            pass

        print('ERROR AGREGANDO ALUMNO EGRESADITOS:', e)

        flash('No se pudo agregar el alumno.')
        return redirect(url_for('edit_order', oid=oid))




@app.route(
    '/egresaditos/<int:oid>/student/<int:student_id>/edit',
    methods=['GET']
)
@login_required
def egresaditos_edit_workshop_student(oid, student_id):
    con = db()
    cur = con.cursor()
    order = cur.execute(
        "SELECT * FROM orders WHERE id=? AND order_module='Egresaditos'",
        (oid,)
    ).fetchone()
    student = cur.execute(
        "SELECT * FROM egresaditos_students WHERE id=? AND order_id=?",
        (student_id, oid)
    ).fetchone()
    con.close()

    if not order or not student:
        flash('No se encontró el alumno o el pedido.')
        return redirect('/orders')

    return render_template(
        'edit_egresadito_student.html',
        order=order,
        student=student
    )


@app.route('/egresaditos/<int:oid>/print-list')
@login_required
def egresaditos_print_list(oid):
    con = db()
    order = con.execute(
        "SELECT * FROM orders WHERE id=? AND order_module='Egresaditos'",
        (oid,)
    ).fetchone()

    if not order:
        con.close()
        flash('No se encontró el pedido de Egresaditos.')
        return redirect('/orders')

    students = con.execute(
        """
        SELECT *
        FROM egresaditos_students
        WHERE order_id=?
        ORDER BY student_name, id
        """,
        (oid,)
    ).fetchall()
    con.close()

    return render_template(
        'print_egresaditos.html',
        order=order,
        students=students
    )


@app.route('/egresaditos/<int:oid>/print-payments')
@login_required
def egresaditos_print_payments(oid):
    """Listado imprimible con el detalle de pagos de todos los alumnos."""
    con = db()
    order = con.execute(
        "SELECT * FROM orders WHERE id=? AND order_module='Egresaditos'",
        (oid,)
    ).fetchone()
    if not order:
        con.close()
        flash('No se encontró el pedido de Egresaditos.')
        return redirect('/orders')

    students = con.execute(
        "SELECT * FROM egresaditos_students WHERE order_id=? ORDER BY student_name, id",
        (oid,)
    ).fetchall()
    installments = con.execute(
        "SELECT installment_number, due_date FROM egresaditos_installments WHERE order_id=? ORDER BY installment_number",
        (oid,)
    ).fetchall()
    payments = con.execute(
        "SELECT * FROM egresaditos_payments WHERE order_id=? ORDER BY payment_date, id",
        (oid,)
    ).fetchall()
    con.close()

    installment_numbers = sorted({
        int(r['installment_number']) for r in installments
        if r['installment_number'] is not None and int(r['installment_number']) > 0
    } | {
        int(r['installment_number']) for r in payments
        if r['installment_number'] is not None and int(r['installment_number']) > 0
    })
    due_dates = {
        int(r['installment_number']): (r['due_date'] or '')
        for r in installments if r['installment_number'] is not None
    }
    by_student = {}
    for p in payments:
        by_student.setdefault(p['student_id'], []).append(p)

    rows = []
    total_contract = total_paid = total_balance = 0.0
    for index, student in enumerate(students, 1):
        student_payments = by_student.get(student['id'], [])
        reservation = [p for p in student_payments
                       if str(p['payment_type'] or '').strip().lower() == 'reserva'
                       or (int(p['installment_number'] or 0) == 0)]
        cells = {}
        for n in installment_numbers:
            cells[n] = [p for p in student_payments
                        if int(p['installment_number'] or 0) == n]
        reservation_amount = sum(float(p['amount'] or 0) for p in reservation)
        paid = sum(float(p['amount'] or 0) for p in student_payments)
        contract = float(student['final_price'] or 0)
        balance = max(contract - paid, 0)
        total_contract += contract
        total_paid += paid
        total_balance += balance
        rows.append({
            'number': index, 'student': student, 'reservation': reservation,
            'reservation_amount': reservation_amount, 'cells': cells,
            'paid': paid, 'balance': balance
        })

    return render_template(
        'print_egresaditos_payments.html',
        order=order, rows=rows, installment_numbers=installment_numbers,
        due_dates=due_dates, total_contract=total_contract,
        total_paid=total_paid, total_balance=total_balance,
        printed_at=datetime.datetime.now().strftime('%d/%m/%Y %H:%M')
    )


@app.route(
    '/egresaditos/<int:oid>/student/<int:student_id>/workshop-update',
    methods=['POST']
)
@login_required
def egresaditos_update_workshop_student(oid, student_id):
    # Actualiza los datos de confeccion sin alterar los pagos del alumno.
    con = db()
    cur = con.cursor()
    try:
        student = cur.execute(
            'SELECT id FROM egresaditos_students WHERE id=? AND order_id=?',
            (student_id, oid)
        ).fetchone()
        if not student:
            con.close()
            flash('No se encontró el alumno en este pedido.')
            return redirect('/orders')

        cur.execute(
            '''
            UPDATE egresaditos_students
            SET student_name=?,
                garment_name=?,
                printed_name=?,
                shirt_size=?,
                jacket_size=?,
                hoodie_size=?,
                detail=?
            WHERE id=? AND order_id=?
            ''',
            (
                (request.form.get('student_name') or '').strip(),
                (request.form.get('garment_name') or '').strip(),
                (request.form.get('printed_name') or '').strip(),
                (request.form.get('shirt_size') or '').strip(),
                (request.form.get('jacket_size') or '').strip(),
                (request.form.get('hoodie_size') or '').strip(),
                (request.form.get('detail') or '').strip(),
                student_id,
                oid
            )
        )
        con.commit()
        con.close()
        flash('Datos de taller actualizados correctamente.')
        return redirect(url_for('edit_order', oid=oid))
    except Exception as e:
        try:
            con.rollback()
        except Exception:
            pass
        try:
            con.close()
        except Exception:
            pass
        print('ERROR ACTUALIZANDO DATOS DE TALLER EGRESADITOS:', e)
        flash('No se pudieron actualizar los datos de taller.')
        return redirect(url_for('edit_order', oid=oid))

@app.route('/orders/<int:oid>/status', methods=['POST'])
@login_required
def update_status(oid):

    status = request.form.get('status')

    # Si quieren entregar el pedido
    if status == 'Entregado':

        con = db()
        cur = con.cursor()

        order = cur.execute(
            'SELECT * FROM orders WHERE id=?',
            (oid,)
        ).fetchone()

        con.close()

        if not order:
            flash('Pedido no encontrado.')
            return redirect('/orders')

        # Antes de entregar, confirmar el pago final
        return redirect(f'/orders/{oid}/delivery-confirm')

    # Resto de los estados
    con = db()
    cur = con.cursor()

    # Si el pedido se termina, conservar la fecha original
    if status == 'Terminado':

        cur.execute(
            '''
            UPDATE orders
            SET status=?,
                finished_at=COALESCE(finished_at, ?)
            WHERE id=?
            ''',
            (status, now(), oid)
        )

    else:

        cur.execute(
            '''
            UPDATE orders
            SET status=?
            WHERE id=?
            ''',
            (status, oid)
        )

    con.commit()

    order = cur.execute(
        'SELECT * FROM orders WHERE id=?',
        (oid,)
    ).fetchone()

    con.close()

    # Mensaje de WhatsApp desde plantilla
    msg = whatsapp_message_for_order(order)
    url = whatsapp_url(order, msg)

    if url:
        return redirect(url)

    return redirect('/orders')

    



@app.route('/orders/<int:oid>/delivery-confirm', methods=['GET', 'POST'])
@login_required
def delivery_confirm(oid):

    con = db()
    cur = con.cursor()

    order = cur.execute(
        'SELECT * FROM orders WHERE id=?',
        (oid,)
    ).fetchone()

    if not order:
        con.close()
        flash('Pedido no encontrado.')
        return redirect('/orders')

    # Datos económicos actuales
    total = float(order.get('total') or 0)
    saldo = max(float(order.get('balance') or 0), 0)

    # Calcular días desde que el pedido quedó terminado
    dias_finalizado = 0
    semanas_atraso = 0
    recargo = 0

    try:
        if order.get('finished_at'):
            fecha_finalizado = datetime.datetime.strptime(
                str(order['finished_at'])[:19],
                '%Y-%m-%d %H:%M:%S'
            )

            dias_finalizado = (
                datetime.datetime.now() - fecha_finalizado
            ).days

            if dias_finalizado > 7:
                semanas_atraso = (dias_finalizado - 1) // 7
                recargo = saldo * 0.10 * semanas_atraso

    except Exception as e:
        print("ERROR calculando recargo de entrega:", e)

    pagado_anterior = max(total - saldo, 0)
    total_a_cobrar = saldo + recargo

    fecha_entrega = datetime.datetime.now().strftime('%Y-%m-%d')

    # ========================================================
    # CONFIRMAR ENTREGA
    # ========================================================

    if request.method == 'POST':

        payment_method = (
            request.form.get('payment_method') or 'Efectivo'
        )

        # Volver a leer los datos actuales del pedido
        order = cur.execute(
            'SELECT * FROM orders WHERE id=?',
            (oid,)
        ).fetchone()

        if not order:
            con.close()
            flash('Pedido no encontrado.')
            return redirect('/orders')

        total = float(order.get('total') or 0)
        saldo = max(float(order.get('balance') or 0), 0)

        # Recalcular el recargo al confirmar el cobro
        recargo = 0

        try:
            if order.get('finished_at'):
                fecha_finalizado = datetime.datetime.strptime(
                    str(order['finished_at'])[:19],
                    '%Y-%m-%d %H:%M:%S'
                )

                dias_finalizado = (
                    datetime.datetime.now() - fecha_finalizado
                ).days

                if dias_finalizado > 7:
                    semanas_atraso = (dias_finalizado - 1) // 7
                    recargo = saldo * 0.10 * semanas_atraso

        except Exception as e:
            print("ERROR recalculando recargo:", e)

        # Saldo original más recargo
        pago_final = saldo + recargo

        # Guardar entrega y pago final
        cur.execute(
            '''
            UPDATE orders
            SET status=?,
                balance=?,
                delivered_at=?,
                delivery_final_payment=?,
                delivery_payment_method=?
            WHERE id=?
            ''',
            (
                'Entregado',
                0,
                fecha_entrega,
                pago_final,
                payment_method,
                oid
            )
        )

        con.commit()
        con.close()

        # Enviar importes al comprobante
        return redirect(
            f'/orders/{oid}/delivery-ticket'
            f'?payment={pago_final}'
            f'&method={payment_method}'
            f'&surcharge={recargo}'
            f'&balance={saldo}'
        )

    con.close()

    return render_template(
        'delivery_confirm.html',
        order=order,
        total=total,
        paid_before=pagado_anterior,
        balance=saldo,
        delivery_date=fecha_entrega,
        surcharge=recargo,
        total_due_today=total_a_cobrar
    )


@app.route('/orders/<int:oid>/delivery-ticket')
@login_required
def delivery_ticket(oid):

    con = db()
    cur = con.cursor()

    order = cur.execute(
        'SELECT * FROM orders WHERE id=?',
        (oid,)
    ).fetchone()

    con.close()

    if not order:
        flash('Pedido no encontrado.')
        return redirect('/orders')

    # Datos enviados desde la confirmación de entrega
    try:
        payment = float(request.args.get('payment') or 0)
    except (TypeError, ValueError):
        payment = 0

    try:
        surcharge = float(request.args.get('surcharge') or 0)
    except (TypeError, ValueError):
        surcharge = 0

    try:
        balance_before = float(request.args.get('balance') or 0)
    except (TypeError, ValueError):
        balance_before = 0

    payment_method = request.args.get('method') or 'Efectivo'

    delivery_date = (
        order.get('delivered_at')
        or datetime.datetime.now().strftime('%Y-%m-%d')
    )

    total = float(order.get('total') or 0)

    # Importe abonado antes de la entrega
    paid_before = max(total - balance_before, 0)

    return render_template(
        'delivery_ticket.html',
        order=order,
        total=total,
        paid_before=paid_before,
        final_payment=payment,
        payment_method=payment_method,
        delivery_date=delivery_date,
        original_balance=balance_before,
        surcharge=surcharge,
        total_due=balance_before + surcharge
    )

@app.route('/orders/<int:oid>/workshop')
@login_required
def workshop(oid):
    con=db()
    order=con.execute('SELECT * FROM orders WHERE id=?',(oid,)).fetchone()
    apparel=con.execute('SELECT * FROM apparel_items WHERE order_id=?',(oid,)).fetchall()
    sponsors=con.execute('SELECT * FROM apparel_sponsors WHERE order_id=?',(oid,)).fetchall()
    grads=con.execute('SELECT * FROM grad_items WHERE order_id=?',(oid,)).fetchall()
    roster=con.execute('SELECT * FROM grad_rosters WHERE order_id=?',(oid,)).fetchone()
    roster_students=[]
    if roster:
        roster_students=con.execute(
            'SELECT * FROM grad_roster_students WHERE roster_id=? ORDER BY position, id',
            (roster['id'],)
        ).fetchall()
        # Adaptar los registros de la lista actual a las claves que usa la plantilla.
        # Si el nombre para estampar está vacío, mostrar el nombre del alumno como respaldo.
        if roster_students:
            grads = [
                {
                    'id': student['id'],
                    'person_name': (student['student_name'] or ''),
                    'student_name': (student['student_name'] or ''),
                    'article_name': (student['article_name'] or student['student_name'] or ''),
                    'note': (student['article_name'] or student['student_name'] or ''),
                    'cap_size': (student['cap_size'] or ''),
                    'stole_size': (student['stole_size'] or ''),
                    'toga_size': (student['toga_size'] or ''),
                    'observations': (student['observations'] or ''),
                    'price': money(student['price']) if 'price' in student.keys() else 0,
                }
                for student in roster_students
            ]
    students=con.execute(
    'SELECT * FROM egresaditos_students WHERE order_id=? ORDER BY id',
    (oid,)
    ).fetchall()
    con.close()
    if order['order_module']=='Indumentaria': return render_template('workshop_indumentaria.html',order=order,apparel=apparel,sponsors=sponsors)
    if order['order_module']=='Birretes/Estolas': return render_template('workshop_egresados.html',order=order,grads=grads,roster=roster,roster_students=roster_students)
    if order['order_module']=='Egresaditos':
        return render_template(
            'workshop_egresaditos.html',
            order=order,
            students=students
        )    
    return redirect(f'/orders/{oid}')

@app.route('/clients')
@login_required
def clients():
    q=(request.args.get('q') or '').strip()
    con=db()
    if q: rows=con.execute('SELECT * FROM clients WHERE name LIKE ? OR phone LIKE ? ORDER BY name',(f'%{q}%',f'%{q}%')).fetchall()
    else: rows=con.execute('SELECT * FROM clients ORDER BY name').fetchall()
    con.close()
    return render_template('clients.html',rows=rows,q=q)

@app.route('/clients/<int:cid>')
@login_required
def client_history(cid):
    con=db(); client=con.execute('SELECT * FROM clients WHERE id=?',(cid,)).fetchone(); rows=con.execute('SELECT * FROM orders WHERE client_id=? ORDER BY id DESC',(cid,)).fetchall(); con.close()
    return render_template('client_history.html',client=client,rows=rows)

@app.route('/cash',methods=['GET','POST'])
@role_required('Admin','Caja')
def cash():
    con=db()
    cur=con.cursor()

    if request.method=='POST':

        module = request.form.get('module') or ''
        concept = request.form.get('concept') or ''
        note = request.form.get('note') or ''

        if module:
            concept = f'[{module}] {concept}'

        cur.execute(
            'INSERT INTO cash(date,dt,type,concept,amount,method,username,note) VALUES(?,?,?,?,?,?,?,?)',
            (
                today(),
                now(),
                request.form.get('type'),
                concept,
                money(request.form.get('amount')),
                request.form.get('method'),
                session['user'],
                note
            )
        )

        con.commit()
        return redirect('/cash')

    q=(request.args.get('q') or '').strip()
    found=[]
    if q: found=cur.execute("SELECT * FROM orders WHERE (code LIKE ? OR client_name LIKE ?) AND balance>0 ORDER BY id DESC",(f'%{q}%',f'%{q}%')).fetchall()
    moves=cur.execute('SELECT * FROM cash ORDER BY id DESC LIMIT 50').fetchall()
    ef,tr,gef,gtr=day_totals(cur,today())
    open_cash=cur.execute("SELECT * FROM cash_sessions WHERE date=? AND status='Abierta' ORDER BY id DESC LIMIT 1",(today(),)).fetchone()
    con.close()
    return render_template('cash.html',moves=moves,efectivo=ef,transferencia=tr,gastos=gef+gtr,gastos_ef=gef,gastos_tr=gtr,saldo_efectivo=ef-gef,saldo_transferencia=tr-gtr,q=q,found=found,open_cash=open_cash)

@app.route('/cash/charge/<int:oid>',methods=['POST'])
@login_required
def cash_charge(oid):
    con=db(); cur=con.cursor()
    order=cur.execute('SELECT * FROM orders WHERE id=?',(oid,)).fetchone()
    amount=money(request.form.get('amount')) or money(order['balance'])
    method=request.form.get('method') or 'Efectivo'
    note=request.form.get('note') or 'Cobro de saldo'
    new_deposit=money(order['deposit'])+amount
    new_balance=max(0,money(order['total'])-new_deposit)
    cur.execute('UPDATE orders SET deposit=?, balance=?, payment_method=? WHERE id=?',(new_deposit,new_balance,method,oid))
    register_cash_payment(cur,oid,order['code'],'Cobro saldo',amount,method,note)
    con.commit(); con.close()
    return redirect('/cash')


@app.route('/finance')
@login_required
def finance():
    month=request.args.get('month') or today()[:7]
    con=db()
    cur=con.cursor()

    rows=cur.execute("""
        SELECT date,
        SUM(CASE WHEN type!='Gasto' THEN amount ELSE 0 END) ingresos,
        SUM(CASE WHEN type='Gasto' THEN amount ELSE 0 END) gastos
        FROM cash
        WHERE substr(date,1,7)=?
        GROUP BY date
        ORDER BY date
    """,(month,)).fetchall()

    ingresos=sum([r['ingresos'] or 0 for r in rows])
    gastos=sum([r['gastos'] or 0 for r in rows])

    efectivo_ingresos=cur.execute("""
        SELECT COALESCE(SUM(amount),0) s FROM cash
        WHERE substr(date,1,7)=? AND method='Efectivo' AND type!='Gasto'
    """,(month,)).fetchone()['s']

    efectivo_gastos=cur.execute("""
        SELECT COALESCE(SUM(amount),0) s FROM cash
        WHERE substr(date,1,7)=? AND method='Efectivo' AND type='Gasto'
    """,(month,)).fetchone()['s']

    transferencia_ingresos=cur.execute("""
        SELECT COALESCE(SUM(amount),0) s FROM cash
        WHERE substr(date,1,7)=? AND method='Transferencia' AND type!='Gasto'
    """,(month,)).fetchone()['s']

    transferencia_gastos=cur.execute("""
        SELECT COALESCE(SUM(amount),0) s FROM cash
        WHERE substr(date,1,7)=? AND method='Transferencia' AND type='Gasto'
    """,(month,)).fetchone()['s']

    module_summary=[]

    modules=[
        ('General','General'),
        ('Indumentaria','Indumentaria'),
        ('Birretes/Estolas','Birretes/Estolas')
    ]

    for key,title in modules:
        ing=cur.execute("""
            SELECT COALESCE(SUM(amount),0) s FROM cash
            WHERE substr(date,1,7)=?
            AND type!='Gasto'
            AND concept LIKE ?
        """,(month,f'%[{key}]%')).fetchone()['s']

        gas=cur.execute("""
            SELECT COALESCE(SUM(amount),0) s FROM cash
            WHERE substr(date,1,7)=?
            AND type='Gasto'
            AND concept LIKE ?
        """,(month,f'%[{key}]%')).fetchone()['s']

        module_summary.append({
            'name': title,
            'ingresos': ing or 0,
            'gastos': gas or 0,
            'resultado': (ing or 0) - (gas or 0)
        })

    mod_rows=cur.execute(
        'SELECT order_module, COUNT(*) c FROM orders WHERE substr(date_taken,1,7)=? GROUP BY order_module',
        (month,)
    ).fetchall()

    con.close()

    return render_template(
        'finance.html',
        month=month,
        rows=rows,
        mod_rows=mod_rows,
        ingresos=ingresos,
        gastos=gastos,
        efectivo_ingresos=efectivo_ingresos,
        efectivo_gastos=efectivo_gastos,
        efectivo_neto=efectivo_ingresos-efectivo_gastos,
        transferencia_ingresos=transferencia_ingresos,
        transferencia_gastos=transferencia_gastos,
        transferencia_neto=transferencia_ingresos-transferencia_gastos,
        module_summary=module_summary
    )
    
@app.route('/finance/day/<date>')
@login_required
def finance_day(date):
    con=db(); cur=con.cursor()
    moves=cur.execute('SELECT * FROM cash WHERE date=? ORDER BY dt',(date,)).fetchall()
    orders=cur.execute('SELECT * FROM orders WHERE date_taken=? OR substr(created_at,1,10)=? ORDER BY id DESC',(date,date)).fetchall()
    session_row=cur.execute('SELECT * FROM cash_sessions WHERE date=? ORDER BY id DESC LIMIT 1',(date,)).fetchone()
    ef,tr,gef,gtr=day_totals(cur,date); con.close()
    return render_template('finance_day.html',date=date,moves=moves,orders=orders,session_row=session_row,ef=ef,tr=tr,gef=gef,gtr=gtr)

@app.route('/cash/open',methods=['POST'])
@role_required('Admin','Caja')
def cash_open():
    con=db(); cur=con.cursor()
    exists=cur.execute("SELECT * FROM cash_sessions WHERE date=? AND status='Abierta'",(today(),)).fetchone()
    if not exists:
        cur.execute('INSERT INTO cash_sessions(date,opened_at,opening_cash,username,notes,status) VALUES(?,?,?,?,?,?)',(today(),now(),money(request.form.get('opening_cash')),session['user'],request.form.get('notes'),'Abierta'))
        con.commit()
    con.close(); return redirect('/cash')

@app.route('/cash/close',methods=['POST'])
@role_required('Admin','Caja')
def cash_close():
    con=db(); cur=con.cursor()
    ses=cur.execute("SELECT * FROM cash_sessions WHERE date=? AND status='Abierta' ORDER BY id DESC LIMIT 1",(today(),)).fetchone()
    ef,tr,gef,gtr=day_totals(cur,today())
    if ses:
        final_cash=money(ses['opening_cash'])+ef-gef
        cur.execute("UPDATE cash_sessions SET closed_at=?, closing_cash=?, total_efectivo=?, total_transferencia=?, total_gastos=?, final_cash=?, notes=?, status='Cerrada' WHERE id=?",(now(),money(request.form.get('closing_cash')),ef,tr,gef+gtr,final_cash,request.form.get('notes'),ses['id']))
        con.commit()
    con.close(); return redirect('/cash')


@app.route('/orders/<int:oid>/pdf')
@login_required
def order_pdf(oid):
    con=db(); cur=con.cursor()
    cur.execute('SELECT * FROM orders WHERE id=%s',(oid,))
    order=cur.fetchone()
    if not order:
        con.close()
        return redirect('/orders')
    cur.execute('SELECT * FROM general_items WHERE order_id=%s',(oid,))
    general=cur.fetchall()
    cur.execute('SELECT * FROM apparel_items WHERE order_id=%s',(oid,))
    apparel=cur.fetchall()
    cur.execute('SELECT * FROM apparel_sponsors WHERE order_id=%s',(oid,))
    sponsors=cur.fetchall()
    cur.execute('SELECT * FROM grad_items WHERE order_id=%s',(oid,))
    grads=cur.fetchall()
    con.close()
    return render_template('order_pdf.html',order=order,general=general,apparel=apparel,sponsors=sponsors,grads=grads,business_phone=PHONE)

@app.route('/orders/<int:oid>/whatsapp')
@login_required
def order_whatsapp(oid):
    con=db(); cur=con.cursor()
    cur.execute('SELECT * FROM orders WHERE id=%s',(oid,))
    order=cur.fetchone()
    con.close()
    if not order:
        return redirect('/orders')
    phone=(order.get('client_phone') or '').replace(' ','').replace('-','').replace('+','')
    if not phone:
        flash("Este pedido no tiene teléfono cargado.")
        return redirect('/orders')
    msg=whatsapp_message_for_order(order)
    return redirect('https://wa.me/54'+phone+'?text='+msg)

@app.route('/egresaditos/payment/<int:payment_id>/ticket')
@login_required
def egresaditos_payment_ticket(payment_id):
    con = db()

    payment = con.execute(
        '''
        SELECT *
        FROM egresaditos_payments
        WHERE id=?
        ''',
        (payment_id,)
    ).fetchone()

    if not payment:
        con.close()
        return "Pago no encontrado", 404

    order = con.execute(
        '''
        SELECT *
        FROM orders
        WHERE id=?
        ''',
        (payment['order_id'],)
    ).fetchone()

    student = con.execute(
        '''
        SELECT *
        FROM egresaditos_students
        WHERE id=?
        ''',
        (payment['student_id'],)
    ).fetchone()

    paid_row = con.execute(
        '''
        SELECT COALESCE(SUM(amount), 0) AS total_paid
        FROM egresaditos_payments
        WHERE order_id=? AND student_id=?
        ''',
        (payment['order_id'], payment['student_id'])
    ).fetchone()

    total_paid_student = float(paid_row['total_paid'] or 0)

    course_paid_row = con.execute(
        '''
        SELECT COALESCE(SUM(amount), 0) AS total_paid
        FROM egresaditos_payments
        WHERE order_id=?
        ''',
        (payment['order_id'],)
    ).fetchone()

    total_course_paid = float(course_paid_row['total_paid'] or 0)
    total_order = float(order['total'] or 0)
    course_balance = max(total_order - total_course_paid, 0)

    con.close()

    return render_template(
        'egresaditos_payment_ticket.html',
        payment=payment,
        order=order,
        student=student,
        total_paid_student=total_paid_student,
        total_course_paid=total_course_paid,
        course_balance=course_balance
    )

# ============================================================
# ELIMINAR PAGO DE EGRESADITOS
# ============================================================

@app.route('/egresaditos/payment/<int:payment_id>/delete', methods=['POST'])
@login_required
def delete_egresaditos_payment(payment_id):

    con = db()

    # Buscar el pago
    payment = con.execute(
        '''
        SELECT *
        FROM egresaditos_payments
        WHERE id=%s
        ''',
        (payment_id,)
    ).fetchone()

    # Si el pago no existe
    if not payment:
        con.close()
        flash('El pago no existe o ya fue eliminado.')
        return redirect('/orders')

    # Guardamos el ID del pedido
    order_id = payment['order_id']

    # Eliminamos solamente este pago
    con.execute(
        '''
        DELETE FROM egresaditos_payments
        WHERE id=%s
        ''',
        (payment_id,)
    )

    con.commit()
    con.close()

    flash('Pago eliminado correctamente.')

    # Volvemos al pedido
    return redirect(f'/orders/{order_id}/edit')


@app.route('/corregir-mia-20260808')
@login_required
def corregir_mia_20260808():

    con = db()
    cur = con.cursor()

    cur.execute(
        '''
        UPDATE orders
        SET finished_at=?
        WHERE code=?
        ''',
        ('2026-08-08 12:00:00', 'FAC-GEN-000061')
    )

    con.commit()

    cur.execute(
        '''
        SELECT code, client_name, status, finished_at, balance
        FROM orders
        WHERE code=?
        ''',
        ('FAC-GEN-000061',)
    )

    order = cur.fetchone()

    con.close()

    return f'''
    <h2>Corrección realizada</h2>
    <p>Código: {order["code"]}</p>
    <p>Cliente: {order["client_name"]}</p>
    <p>Estado: {order["status"]}</p>
    <p>Fecha de finalización: {order["finished_at"]}</p>
    <p>Saldo: ${order["balance"]}</p>
    <br>
    <a href="/orders">Volver a pedidos</a>
    '''

init()
    
if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)))
