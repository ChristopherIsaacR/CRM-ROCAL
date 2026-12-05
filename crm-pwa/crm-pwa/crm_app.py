"""CRM ROCAL - backend Flask + SQLite. Uso: python app.py  ->  http://localhost:8000"""
import os, io, csv, sqlite3, secrets
from datetime import datetime, timedelta
from flask import Flask, request, jsonify, session, g, send_from_directory, Response
from werkzeug.security import generate_password_hash, check_password_hash

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.environ.get("CRM_DB", os.path.join(BASE, "crm.db"))
DATABASE_URL = next((os.environ[k] for k in ("DATABASE_URL", "POSTGRES_URL", "POSTGRES_URL_NON_POOLING", "POSTGRES_PRISMA_URL", "DATABASE_URL_UNPOOLED") if os.environ.get(k)), None)
PG = bool(DATABASE_URL)          # Postgres (Vercel/Neon) si hay URL; si no, SQLite local
ON_VERCEL = bool(os.environ.get("VERCEL"))
if PG:
    import psycopg
    from psycopg.rows import dict_row
    IntegrityErr = psycopg.IntegrityError
else:
    IntegrityErr = sqlite3.IntegrityError


def secret_key():
    k = os.environ.get("SECRET_KEY")
    if k:
        return k
    if ON_VERCEL:
        raise RuntimeError("Falta la variable de entorno SECRET_KEY")
    f = os.path.join(BASE, ".secret")
    if not os.path.exists(f):
        with open(f, "w") as fh:
            fh.write(secrets.token_hex(32))
    return open(f).read().strip()


app = Flask(__name__, static_folder=os.path.join(BASE, "public"), static_url_path="")
app.secret_key = secret_key()
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE=ON_VERCEL,
                  PERMANENT_SESSION_LIFETIME=timedelta(days=30), MAX_CONTENT_LENGTH=4 * 1024 * 1024)


class Conn:
    """Envoltorio mínimo: mismas consultas con '?' para SQLite y Postgres."""
    def __init__(s):
        if PG:
            s.c = psycopg.connect(DATABASE_URL, row_factory=dict_row, prepare_threshold=None)
        else:
            s.c = sqlite3.connect(DB)
            s.c.row_factory = sqlite3.Row
            s.c.execute("pragma foreign_keys=on")

    def x(s, sql, a=()):
        return s.c.execute(sql.replace("?", "%s") if PG else sql, tuple(a))

    def ins(s, sql, a=()):
        if PG:
            return s.x(sql + " returning id", a).fetchone()["id"]
        return s.x(sql, a).lastrowid

    def many(s, sql, rs):
        if PG:
            with s.c.cursor() as cur:
                cur.executemany(sql.replace("?", "%s"), rs)
        else:
            s.c.executemany(sql, rs)

    def one(s, sql, a=()):
        r = s.x(sql, a).fetchone()
        return dict(r) if r else None

    def all(s, sql, a=()):
        return [dict(r) for r in s.x(sql, a).fetchall()]

    def commit(s):
        s.c.commit()

    def close(s):
        s.c.close()


# tabla -> columnas editables (lista blanca)
T = {
    "contacts": "type company first last email phone cell position address cp country state city notes source assigned".split(),
    "opps": "contact_id name kind stage projection currency assigned description priority expected prob".split(),
    "actions": "opp_id contact_id kind scheduled description assigned done result".split(),
    "notes": "contact_id text".split(),
    "products": "sku name line description price stock active".split(),
    "stages": "name type pos".split(),
    "sources": ["name"],
    "goals": "name start end target progress".split(),
    "schedules": "name start end days".split(),
}
ADMIN_ONLY = {"stages", "sources", "schedules", "products", "goals"}
COLS = {"contacts": "type text default 'prospect',company,first,last,email,phone,cell,position,address,cp,country default 'México',state,city,notes,source,assigned integer,deleted integer default 0",
        "opps": "contact_id integer,name,kind default 'Venta',stage,projection real default 0,currency default 'MXN',assigned integer,description,priority default 'Normal',expected,prob",
        "actions": "opp_id integer,contact_id integer,kind,scheduled,description,assigned integer,done integer default 0,result",
        "notes": "contact_id integer,text,user_name",
        "products": "sku,name,line,description,price real default 0,stock integer default 0,active integer default 1",
        "stages": "name,type,pos integer",
        "sources": "name",
        "goals": "name,start,end,target real default 0,progress real default 0",
        "schedules": "name,start,end,days",
        "quotes": "folio integer,title,contact_id integer,opp_id integer,stage default 'Enviada',total real,currency default 'MXN',views integer default 0"}


def now():
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def db():
    if "db" not in g:
        g.db = Conn()
    return g.db


@app.teardown_appcontext
def close(_):
    d = g.pop("db", None)
    if d:
        d.close()


def rows(sql, *a):
    return db().all(sql, a)


def log(text):
    db().x("insert into log(text,created) values(?,?)", (text, now()))


def ddl(spec):
    out = []
    for col in spec.split(","):
        tk = col.split()
        n, r = tk[0], tk[1:]
        if not r or r[0] == "default":
            r = ["text"] + r
        if r[0] == "real":
            r[0] = "double precision"
        out.append(f'"{n}" ' + " ".join(r))
    return ",".join(out)


_ready = False


def init():
    global _ready
    if _ready:
        return
    c = Conn()
    pk = "serial primary key" if PG else "integer primary key autoincrement"
    for t, cols in COLS.items():
        c.x(f"create table if not exists {t}(id {pk},{ddl(cols)},created text,updated text)")
    c.x(f"create table if not exists quote_items(id {pk},quote_id integer references quotes(id) on delete cascade,product_id integer,name text,price double precision,discount double precision,qty double precision)")
    c.x(f"create table if not exists users(id {pk},name text,email text unique,pw text,role text default 'vendedor',active integer default 1,phone text,cell text,created text)")
    c.x(f"create table if not exists log(id {pk},text text,created text)")
    c.x("create index if not exists i_c on contacts(type,deleted)")
    c.x("create index if not exists i_a on actions(done,scheduled)")
    if not c.one("select 1 as n from users"):
        pw = os.environ.get("CRM_ADMIN_PASSWORD")
        if not pw:
            if PG:
                raise RuntimeError("Define CRM_ADMIN_PASSWORD (8+ caracteres) para crear el usuario inicial")
            pw = secrets.token_urlsafe(9)
            print(f"\n*** Contraseña inicial generada: {pw} ***\n")
        mail = os.environ.get("CRM_ADMIN_EMAIL", "ccrocal@gmail.com").strip().lower()
        n = now()
        c.x("insert into users(name,email,pw,role,created) values(?,?,?,?,?)", (os.environ.get("CRM_ADMIN_NAME", "LUIS ROMERO"), mail, generate_password_hash(pw), "admin", n))
        print(f"Usuario inicial: {mail}")
        for i, (s, ty) in enumerate([("Consultoría", "Seguimiento"), ("Seguimiento", "Seguimiento"), ("Envío de Cotización", "Seguimiento"), ("Anticipo y firma de contrato", "Seguimiento"), ("Ejecución del servicio", "Seguimiento"), ("Servicio Post Venta", "Seguimiento"), ("Completado", "Completado"), ("Seguimiento Largo Plazo", "Seguimiento"), ("No interesado", "Fallido"), ("Sin Contacto", "Fallido")]):
            c.x("insert into stages(name,type,pos,created,updated) values(?,?,?,?,?)", (s, ty, i, n, n))
        for s in ["Referido", "Prospectado", "Página Web", "Facebook", "Tik Tok", "Instagram", "WhatsApp", "Youtube"]:
            c.x("insert into sources(name,created,updated) values(?,?,?)", (s, n, n))
        for a in [("Matutino", "09:00:00", "14:00:00", "De Lunes a Sábado"), ("Vespertino", "15:00:00", "17:00:00", "De Lunes a Sábado")]:
            c.x('insert into schedules(name,"start","end",days,created,updated) values(?,?,?,?,?,?)', (*a, n, n))
        if os.environ.get("CRM_DEMO", "1") != "0":
            for co, ph in [("Constructora Ing. Pablo Salas", ""), ("Tecnica 52", "2462073556"), ("Jardin de niños Adolfo López Mateos", ""), ("Jardin de niños Alvaro Obregon", "221569417"), ("Reyes Monarca Zahuantitla", ""), ("Lic Alan Montes", ""), ("Maru", ""), ("lavador de gases", "2383034656")]:
                c.x("insert into contacts(type,company,phone,assigned,created,updated) values('prospect',?,?,1,?,?)", (co, ph, n, n))
            for co, em, ph in [("Cobat", "", "2481037895"), ("Carolina Hernandez", "", "2224912766"), ("INCREMENTA CRM", "clientes1@incrementacrm.com.mx", "3311331133"), ("PARTICULAR", "", "")]:
                c.x("insert into contacts(type,company,email,phone,assigned,created,updated) values('client',?,?,?,1,?,?)", (co, em, ph, n, n))
            for cid in (1, 2):
                c.x("insert into opps(contact_id,name,stage,assigned,description,created,updated) values(?,?,?,1,?,?,?)", (cid, "Seguimiento a cliente", "Seguimiento", "Contactar al prospecto para darle más información.", n, n))
                c.x("insert into actions(opp_id,contact_id,kind,scheduled,description,assigned,created,updated) values(?,?,?,?,?,1,?,?)", (cid, cid, "Llamada" if cid == 2 else "WhatsApp", (datetime.now() - timedelta(days=14)).strftime("%Y-%m-%dT09:00:00"), "Seguimiento al prospecto.", n, n))
            for p in [("BASE DE DATOS BIMSA ACTIVECOST COMPLETA", 300), ("BASE DE DATOS SCT", 300), ("BASE DE DATOS COMPLETA PRISMA MASTER", 400)]:
                c.x("insert into products(name,price,created,updated) values(?,?,?,?)", (*p, n, n))
    c.commit()
    c.close()
    _ready = True


@app.before_request
def guard():
    if request.path.startswith("/api/"):
        if ON_VERCEL and not PG:
            return jsonify(error="Falta DATABASE_URL: conecta la base Neon al proyecto o agrégala en Environment Variables y haz Redeploy"), 500
        try:
            init()
        except Exception as e:
            import traceback
            traceback.print_exc()
            return jsonify(error=f"Error de base de datos ({type(e).__name__}): {str(e)[:150]}"), 500
        if request.path not in ("/api/login", "/api/health") and "uid" not in session:
            return jsonify(error="No autenticado"), 401


def me():
    return db().one("select id,name,email,role from users where id=? and active=1", (session.get("uid"),))


def admin():
    u = me()
    return bool(u and u["role"] == "admin")


@app.get("/api/health")
def health():
    return jsonify(ok=1, db="postgres" if PG else "sqlite")


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.post("/api/login")
def login():
    j = request.get_json(silent=True) or {}
    u = db().one("select * from users where email=? and active=1", ((j.get("email") or "").strip().lower(),))
    if not u or not check_password_hash(u["pw"], j.get("password") or ""):
        return jsonify(error="Credenciales incorrectas"), 401
    session.clear()
    session.permanent = True
    session["uid"] = u["id"]
    return jsonify(id=u["id"], name=u["name"], email=u["email"], role=u["role"])


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify(ok=1)


@app.get("/api/me")
def whoami():
    u = me()
    return jsonify(u) if u else (jsonify(error="No autenticado"), 401)


@app.put("/api/profile")
def profile():
    j = request.get_json(silent=True) or {}
    name = (j.get("name") or "").strip()
    email = (j.get("email") or "").strip().lower()
    if not name or "@" not in email:
        return jsonify(error="Nombre y un correo válido son requeridos"), 400
    try:
        db().x("update users set name=?,email=?,phone=?,cell=? where id=?", (name, email, (j.get("phone") or "").strip(), (j.get("cell") or "").strip(), session["uid"]))
        db().commit()
    except IntegrityErr:
        return jsonify(error="Ese correo ya está en uso"), 400
    return jsonify(ok=1)


def admins_left(exclude=None):
    return db().one("select count(*) as n from users where role='admin' and active=1 and id<>?", (exclude or 0,))["n"]


@app.put("/api/users/<int:i>")
def user_edit(i):
    if not admin():
        return jsonify(error="Solo administradores"), 403
    j = request.get_json(silent=True) or {}
    u = db().one("select * from users where id=?", (i,))
    if not u:
        return jsonify(error="Usuario no encontrado"), 404
    name = (j.get("name") or u["name"]).strip()
    email = (j.get("email") or u["email"]).strip().lower()
    role = j.get("role") if j.get("role") in ("admin", "vendedor") else u["role"]
    active = int(j.get("active", u["active"]))
    if (role != "admin" or not active) and u["role"] == "admin" and u["active"] and admins_left(i) == 0:
        return jsonify(error="Debe quedar al menos un administrador activo"), 400
    pw = u["pw"]
    if j.get("password"):
        if len(j["password"]) < 8:
            return jsonify(error="La contraseña debe tener 8+ caracteres"), 400
        pw = generate_password_hash(j["password"])
    try:
        db().x("update users set name=?,email=?,role=?,active=?,pw=? where id=?", (name, email, role, active, pw, i))
        db().commit()
    except IntegrityErr:
        return jsonify(error="Ese correo ya está en uso"), 400
    return jsonify(ok=1)


@app.delete("/api/users/<int:i>")
def user_del(i):
    if not admin():
        return jsonify(error="Solo administradores"), 403
    if i == session["uid"]:
        return jsonify(error="No puedes eliminar tu propio usuario"), 400
    u = db().one("select * from users where id=?", (i,))
    if not u:
        return jsonify(error="Usuario no encontrado"), 404
    if u["role"] == "admin" and u["active"] and admins_left(i) == 0:
        return jsonify(error="Debe quedar al menos un administrador activo"), 400
    for t in ("contacts", "opps", "actions"):
        db().x(f"update {t} set assigned=? where assigned=?", (session["uid"], i))
    db().x("delete from users where id=?", (i,))
    log(f"Usuario eliminado: {u['name']}.")
    db().commit()
    return jsonify(ok=1)


@app.post("/api/reassign")
def reassign():
    if not admin():
        return jsonify(error="Solo administradores"), 403
    j = request.get_json(silent=True) or {}
    a, b = int(j.get("from") or 0), int(j.get("to") or 0)
    if not a or not b or a == b:
        return jsonify(error="Elige dos usuarios distintos"), 400
    for t in ("contacts", "opps", "actions"):
        db().x(f"update {t} set assigned=?,updated=? where assigned=?" if t != "actions" else "update actions set assigned=?,updated=? where assigned=? and done=0", (b, now(), a))
    db().commit()
    return jsonify(ok=1)


@app.post("/api/password")
def password():
    j = request.get_json(silent=True) or {}
    u = db().one("select * from users where id=?", (session["uid"],))
    if not check_password_hash(u["pw"], j.get("old") or "") or len(j.get("new") or "") < 8:
        return jsonify(error="Contraseña actual incorrecta o nueva menor a 8 caracteres"), 400
    db().x("update users set pw=? where id=?", (generate_password_hash(j["new"]), u["id"]))
    db().commit()
    return jsonify(ok=1)


@app.get("/api/state")
def state():
    d = {t: rows(f"select * from {t}" + (" where deleted=0 order by updated desc" if t == "contacts" else " order by pos" if t == "stages" else " order by id")) for t in T}
    d["quotes"] = rows("select q.*,coalesce(nullif(c.company,''),trim(coalesce(c.first,'')||' '||coalesce(c.last,''))) as contact_name from quotes q left join contacts c on c.id=q.contact_id order by q.id desc")
    d["users"] = rows("select id,name,email,role,active,phone,cell from users")
    d["log"] = rows("select * from log order by id desc limit 100")
    return jsonify(d)


@app.post("/api/users")
def user_new():
    j = request.get_json(silent=True) or {}
    if not admin():
        return jsonify(error="Solo administradores"), 403
    if not j.get("name") or not j.get("email") or len(j.get("password") or "") < 8:
        return jsonify(error="Nombre, correo y contraseña (8+) requeridos"), 400
    try:
        i = db().ins("insert into users(name,email,pw,role,created) values(?,?,?,?,?)", (j["name"], j["email"].strip().lower(), generate_password_hash(j["password"]), j.get("role") if j.get("role") in ("admin", "vendedor") else "vendedor", now()))
        db().commit()
    except IntegrityErr:
        return jsonify(error="Ese correo ya existe"), 400
    return jsonify(id=i)


def clean(t, j):
    return {k: j[k] for k in T[t] if k in j}


def qcols(d):
    return ",".join(f'"{k}"' for k in d)


@app.post("/api/<t>")
def create(t):
    if t not in T or (t in ADMIN_ONLY and not admin()):
        return jsonify(error="No permitido"), 403
    d = clean(t, request.get_json(silent=True) or {})
    if t == "contacts" and not (d.get("company") or d.get("first")):
        return jsonify(error="El nombre es requerido"), 400
    if t == "notes":
        d["user_name"] = me()["name"]
    d["created"] = d["updated"] = now()
    i = db().ins(f"insert into {t}({qcols(d)}) values({','.join('?' * len(d))})", list(d.values()))
    who = me()["name"]
    if t == "contacts":
        log(f"Ha creado un nuevo {'cliente' if d.get('type') == 'client' else 'prospecto'} llamado “{d.get('company') or d.get('first')}” asignado a {who}.")
    elif t == "opps":
        log(f"{who} ha creado la oportunidad “{d.get('name')}”.")
    elif t == "actions":
        log(f"Ha agendado {d.get('kind')} para la oportunidad #{d.get('opp_id')}.")
    db().commit()
    return jsonify(id=i)


@app.put("/api/<t>/<int:i>")
def update(t, i):
    if t not in T or (t in ADMIN_ONLY and not admin()):
        return jsonify(error="No permitido"), 403
    d = clean(t, request.get_json(silent=True) or {})
    old = db().one("select name from stages where id=?", (i,)) if t == "stages" else None
    d["updated"] = now()
    db().x(f"update {t} set {','.join(chr(34) + k + chr(34) + '=?' for k in d)} where id=?", [*d.values(), i])
    if old and d.get("name") and d["name"] != old["name"]:
        db().x("update opps set stage=? where stage=?", (d["name"], old["name"]))
    if t == "contacts":
        log(f"Ha editado un prospecto/cliente (#{i}).")
    db().commit()
    return jsonify(ok=1)


@app.delete("/api/<t>/<int:i>")
def delete(t, i):
    if t not in T or (t in ADMIN_ONLY and not admin()):
        return jsonify(error="No permitido"), 403
    if t == "stages":
        st = db().one("select name from stages where id=?", (i,))
        if st and db().one("select count(*) as n from opps where stage=?", (st["name"],))["n"]:
            return jsonify(error="Hay oportunidades en esta etapa; muévelas antes de eliminarla"), 400
    if t == "contacts":
        db().x("update contacts set deleted=1,updated=? where id=?", (now(), i))
        log(f"Prospecto/cliente eliminado (#{i}).")
    else:
        db().x(f"delete from {t} where id=?", (i,))
    db().commit()
    return jsonify(ok=1)


@app.post("/api/quotes")
def quote_new():
    j = request.get_json(silent=True) or {}
    items = []
    for it in j.get("items") or []:
        p = db().one("select * from products where id=?", (it.get("product_id"),))
        if p:
            items.append((p["id"], p["name"], p["price"], max(0, min(100, float(it.get("discount") or 0))), max(0.0, float(it.get("qty") or 1))))
    if not items or not j.get("contact_id"):
        return jsonify(error="Cliente y al menos un producto requeridos"), 400
    sub = sum(p * q * (1 - d / 100) for _, _, p, d, q in items)
    total = round(sub * (1 + float(j.get("tax") or 0) / 100), 2)
    folio = db().one("select coalesce(max(folio),0)+1 as n from quotes")["n"]
    n = now()
    q = db().ins("insert into quotes(folio,title,contact_id,opp_id,total,created,updated) values(?,?,?,?,?,?,?)", (folio, j.get("title") or f"Cotización {folio}", j["contact_id"], j.get("opp_id"), total, n, n))
    db().many("insert into quote_items(quote_id,product_id,name,price,discount,qty) values(?,?,?,?,?,?)", [(q, *it) for it in items])
    log(f"Ha creado la cotización #{folio}.")
    db().commit()
    return jsonify(id=q, folio=folio, total=total)


@app.post("/api/quotes/<int:i>/stage")
def quote_stage(i):
    st = (request.get_json(silent=True) or {}).get("stage")
    if st not in ("Enviada", "Aprobada", "Rechazada"):
        return jsonify(error="Etapa inválida"), 400
    db().x("update quotes set stage=?,updated=? where id=?", (st, now(), i))
    db().commit()
    return jsonify(ok=1)


@app.get("/api/export")
def export():
    cols = "type company first last email phone cell position address cp country state city source notes".split()
    o = io.StringIO()
    w = csv.writer(o)
    w.writerow(cols)
    for r in rows("select * from contacts where deleted=0"):
        w.writerow([r[c] for c in cols])
    return Response("\ufeff" + o.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=clientes_prospectos.csv"})


@app.post("/api/import")
def import_csv():
    f = request.files.get("file")
    if not f:
        return jsonify(error="Archivo requerido"), 400
    rd = csv.DictReader(io.StringIO(f.read().decode("utf-8-sig", "replace")))
    n, k = now(), 0
    for r in rd:
        d = {c: (r.get(c) or "").strip() for c in T["contacts"] if c in r}
        if not (d.get("company") or d.get("first")):
            continue
        d["type"] = "client" if d.get("type") == "client" else "prospect"
        d["assigned"] = session["uid"]
        d["created"] = d["updated"] = n
        db().x(f"insert into contacts({qcols(d)}) values({','.join('?' * len(d))})", list(d.values()))
        k += 1
        if k >= 3000:
            break
    log(f"Importación: {k} registros.")
    db().commit()
    return jsonify(imported=k)


if __name__ == "__main__":
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", 8000)))
