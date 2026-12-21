"""
Вебінтерфейс бази даних «Родовища корисних копалин».
Flask + PyMySQL + MariaDB, діаграми — Chart.js.

Запуск:  python app.py   →   http://127.0.0.1:5000
"""
import os
from decimal import Decimal

import pymysql
from flask import Flask, flash, redirect, render_template, request, url_for, abort
from jinja2 import DictLoader

# ----------------------------------------------------------------------
# НАЛАШТУВАННЯ ПІДКЛЮЧЕННЯ ДО БАЗИ — змініть пароль на свій (той, що задали
# під час встановлення MariaDB для користувача root)
# ----------------------------------------------------------------------
DB_HOST = os.environ.get("DB_HOST", "localhost")
DB_PORT = int(os.environ.get("DB_PORT", "3306"))
DB_USER = os.environ.get("DB_USER", "root")
DB_PASSWORD = os.environ.get("DB_PASSWORD", "")
DB_NAME = "mineral_deposits"

app = Flask(__name__)
app.secret_key = "mineral-deposits-course-project"


def connect():
    return pymysql.connect(
        host=DB_HOST, port=DB_PORT, user=DB_USER, password=DB_PASSWORD,
        database=DB_NAME, charset="utf8mb4", autocommit=True,
        cursorclass=pymysql.cursors.DictCursor,
    )


def query(sql, args=()):
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, args)
            return cur.fetchall()
    finally:
        conn.close()


def execute(sql, args=()):
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, args)
    finally:
        conn.close()


# ----------------------------------------------------------------------
# ОПИС ТАБЛИЦЬ: за ним автоматично будуються форми, списки й перевірки
# kind: text | int | dec | date | fk | enum
# ----------------------------------------------------------------------
def C(name, label, kind="text", required=True, ref=None, options=None):
    return dict(name=name, label=label, kind=kind, required=required, ref=ref, options=options)


def T(title, pk, cols, one="запис"):
    return dict(title=title, pk=pk, cols=cols, one=one)


STATUSES = ["Розробляється", "Законсервоване", "Розвідане"]

TABLES = {
    "regions": T("Області", ["region_id"], [
        C("region_name", "Назва області")]),
    "districts": T("Райони", ["district_id"], [
        C("region_id", "Область", "fk", ref=("regions", "region_id", "region_name")),
        C("district_name", "Назва району")]),
    "mineral_groups": T("Групи корисних копалин", ["group_id"], [
        C("group_name", "Назва групи")]),
    "minerals": T("Корисні копалини", ["mineral_id"], [
        C("group_id", "Група", "fk", ref=("mineral_groups", "group_id", "group_name")),
        C("mineral_name", "Назва копалини"),
        C("unit", "Одиниця виміру")]),
    "extraction_methods": T("Способи видобутку", ["method_id"], [
        C("method_name", "Спосіб видобутку")]),
    "deposits": T("Родовища", ["deposit_id"], [
        C("district_id", "Район", "fk", ref=("districts", "district_id", "district_name")),
        C("method_id", "Спосіб видобутку", "fk", ref=("extraction_methods", "method_id", "method_name")),
        C("deposit_name", "Назва родовища"),
        C("discovery_year", "Рік відкриття", "int", required=False),
        C("status", "Статус", "enum", options=STATUSES)]),
    "deposit_minerals": T("Запаси копалин", ["deposit_id", "mineral_id"], [
        C("deposit_id", "Родовище", "fk", ref=("deposits", "deposit_id", "deposit_name")),
        C("mineral_id", "Копалина", "fk", ref=("minerals", "mineral_id", "mineral_name")),
        C("reserves", "Запаси", "dec")]),
    "companies": T("Надрокористувачі", ["company_id"], [
        C("company_name", "Назва підприємства"),
        C("edrpou", "Код ЄДРПОУ (8 цифр)"),
        C("phone", "Телефон", required=False)]),
    "licenses": T("Спеціальні дозволи", ["license_id"], [
        C("deposit_id", "Родовище", "fk", ref=("deposits", "deposit_id", "deposit_name")),
        C("company_id", "Підприємство", "fk", ref=("companies", "company_id", "company_name")),
        C("license_number", "Номер дозволу"),
        C("issue_date", "Дата видачі", "date"),
        C("expiry_date", "Діє до", "date")]),
    "production": T("Видобуток", ["production_id"], [
        C("deposit_id", "Родовище", "fk", ref=("deposits", "deposit_id", "deposit_name")),
        C("mineral_id", "Копалина", "fk", ref=("minerals", "mineral_id", "mineral_name")),
        C("production_year", "Рік", "int"),
        C("volume", "Обсяг видобутку", "dec")]),
}


def cfg_or_404(name):
    if name not in TABLES:
        abort(404)
    return TABLES[name]


def auto_pk(cfg):
    """Первинний ключ, який генерує сама БД (його немає серед полів форми)."""
    names = [c["name"] for c in cfg["cols"]]
    return [k for k in cfg["pk"] if k not in names]


# ----------------------------------------------------------------------
# Допоміжні функції
# ----------------------------------------------------------------------
def fetch_rows(name):
    cfg = TABLES[name]
    select, joins = ["t.*"], []
    for i, c in enumerate(cfg["cols"]):
        if c["kind"] == "fk":
            rt, rid, rl = c["ref"]
            joins.append(f"LEFT JOIN `{rt}` j{i} ON j{i}.`{rid}` = t.`{c['name']}`")
            select.append(f"j{i}.`{rl}` AS `{c['name']}__label`")
    order = ", ".join(f"t.`{k}`" for k in cfg["pk"])
    sql = f"SELECT {', '.join(select)} FROM `{name}` t {' '.join(joins)} ORDER BY {order}"
    return query(sql)


def fk_options(cfg):
    opts = {}
    for c in cfg["cols"]:
        if c["kind"] == "fk":
            rt, rid, rl = c["ref"]
            opts[c["name"]] = query(f"SELECT `{rid}` AS id, `{rl}` AS label FROM `{rt}` ORDER BY `{rl}`")
    return opts


def parse_form(cfg, form):
    values = {}
    for c in cfg["cols"]:
        raw = (form.get(c["name"]) or "").strip()
        if raw == "":
            if c["required"]:
                raise ValueError(f"Поле «{c['label']}» обов’язкове для заповнення.")
            values[c["name"]] = None
            continue
        try:
            if c["kind"] in ("int", "fk"):
                values[c["name"]] = int(raw)
            elif c["kind"] == "dec":
                values[c["name"]] = Decimal(raw.replace(",", ".").replace(" ", ""))
            elif c["kind"] == "enum":
                if raw not in c["options"]:
                    raise ValueError(f"Недопустиме значення поля «{c['label']}».")
                values[c["name"]] = raw
            else:
                values[c["name"]] = raw
        except (ValueError, ArithmeticError) as e:
            if isinstance(e, ValueError) and "Недопустиме" in str(e):
                raise
            raise ValueError(f"Поле «{c['label']}» містить некоректне число: «{raw}».")
    return values


def friendly(e):
    code = e.args[0] if e.args else 0
    msg = e.args[1] if len(e.args) > 1 else str(e)
    if code == 1062:
        return "Обмеження унікальності: такий запис (або таке значення) уже існує в базі даних."
    if code == 1451:
        return "Неможливо видалити: на цей запис посилаються інші таблиці (порушення зовнішнього ключа)."
    if code == 1452:
        return ("Порушення зовнішнього ключа: пов’язаного запису не існує. "
                "Для видобутку копалина має бути внесена в запаси цього родовища.")
    if code in (4025, 3819):
        return ("Порушено обмеження CHECK: від’ємні значення, дата закінчення раніше за дату видачі "
                "або недопустимий статус.")
    if code in (1406, 1264):
        return "Значення задовге або виходить за допустимі межі."
    return f"Помилка бази даних: {msg}"


def pk_from(cfg, source, prefix=""):
    return {k: source.get(prefix + k) for k in cfg["pk"]}


def pk_where(cfg, pk):
    return " AND ".join(f"`{k}` = %s" for k in cfg["pk"]), [pk[k] for k in cfg["pk"]]


@app.template_global()
def pkargs(cfg, row):
    return {k: row[k] for k in cfg["pk"]}


@app.template_filter("fmt")
def fmt(v):
    if isinstance(v, Decimal):
        s = f"{v:,.2f}".replace(",", " ").replace(".", ",")
        return s[:-3] if s.endswith(",00") else s
    return "—" if v is None else v


# ----------------------------------------------------------------------
# Сторінки
# ----------------------------------------------------------------------
@app.route("/")
def index():
    stats = {
        "Родовищ": query("SELECT COUNT(*) n FROM deposits")[0]["n"],
        "Видів копалин": query("SELECT COUNT(*) n FROM minerals")[0]["n"],
        "Надрокористувачів": query("SELECT COUNT(*) n FROM companies")[0]["n"],
        "Чинних дозволів": query("SELECT COUNT(*) n FROM licenses WHERE expiry_date >= CURDATE()")[0]["n"],
    }
    by_status = query("SELECT status AS k, COUNT(*) AS v FROM deposits GROUP BY status ORDER BY v DESC")
    prod = query("""SELECT m.mineral_name AS k, COUNT(DISTINCT p.deposit_id) AS v
                    FROM production p JOIN minerals m ON m.mineral_id = p.mineral_id
                    GROUP BY m.mineral_id, m.mineral_name ORDER BY v DESC, m.mineral_name""")
    return render_template("index.html", stats=stats, by_status=by_status, prod=prod, tables=TABLES)


def render_table_page(name, form_values=None, edit_pk=None):
    cfg = TABLES[name]
    return render_template(
        "table.html", name=name, cfg=cfg, tables=TABLES, rows=fetch_rows(name),
        options=fk_options(cfg), form_values=form_values or {}, edit_pk=edit_pk,
        auto=auto_pk(cfg))


@app.route("/t/<name>")
def table_page(name):
    cfg = cfg_or_404(name)
    values, edit_pk = {}, None
    if any(request.args.get(k) for k in cfg["pk"]):
        edit_pk = pk_from(cfg, request.args)
        where, args = pk_where(cfg, edit_pk)
        found = query(f"SELECT * FROM `{name}` WHERE {where}", args)
        if not found:
            flash("Запис не знайдено.", "danger")
            return redirect(url_for("table_page", name=name))
        values = {k: ("" if v is None else v) for k, v in found[0].items()}
    return render_table_page(name, values, edit_pk)


@app.route("/t/<name>/save", methods=["POST"])
def save(name):
    cfg = cfg_or_404(name)
    editing = request.form.get("_mode") == "edit"
    edit_pk = pk_from(cfg, request.form, "_pk_") if editing else None
    try:
        values = parse_form(cfg, request.form)
        if editing:
            sets = [c["name"] for c in cfg["cols"] if c["name"] not in cfg["pk"]]
            where, wargs = pk_where(cfg, edit_pk)
            execute(f"UPDATE `{name}` SET " + ", ".join(f"`{s}` = %s" for s in sets) + f" WHERE {where}",
                    [values[s] for s in sets] + wargs)
            flash("Зміни збережено.", "success")
        else:
            cols = list(values)
            execute(f"INSERT INTO `{name}` (" + ", ".join(f"`{c}`" for c in cols) + ") VALUES ("
                    + ", ".join(["%s"] * len(cols)) + ")", [values[c] for c in cols])
            flash("Запис успішно додано.", "success")
        return redirect(url_for("table_page", name=name))
    except ValueError as e:
        flash(str(e), "danger")
    except pymysql.MySQLError as e:
        flash(friendly(e), "danger")
    return render_table_page(name, dict(request.form), edit_pk)


@app.route("/t/<name>/delete", methods=["POST"])
def delete(name):
    cfg = cfg_or_404(name)
    pk = pk_from(cfg, request.form, "_pk_")
    where, args = pk_where(cfg, pk)
    try:
        execute(f"DELETE FROM `{name}` WHERE {where}", args)
        flash("Запис видалено.", "success")
    except pymysql.MySQLError as e:
        flash(friendly(e), "danger")
    return redirect(url_for("table_page", name=name))


@app.route("/reports")
def reports():
    by_region = query("""SELECT r.region_name AS k, COUNT(d.deposit_id) AS v
                         FROM regions r
                         LEFT JOIN districts di ON di.region_id = r.region_id
                         LEFT JOIN deposits d ON d.district_id = di.district_id
                         GROUP BY r.region_id, r.region_name ORDER BY v DESC, r.region_name""")
    by_method = query("""SELECT em.method_name AS k, COUNT(d.deposit_id) AS v
                         FROM extraction_methods em
                         LEFT JOIN deposits d ON d.method_id = em.method_id
                         GROUP BY em.method_id, em.method_name ORDER BY v DESC""")
    iron = query("""SELECT p.production_year AS k, ROUND(SUM(p.volume), 2) AS v
                    FROM production p JOIN minerals m ON m.mineral_id = p.mineral_id
                    WHERE m.mineral_name = 'Залізна руда'
                    GROUP BY p.production_year ORDER BY p.production_year""")
    summary = query("""SELECT d.deposit_name, r.region_name, di.district_name, em.method_name,
                              d.status, d.discovery_year,
                              GROUP_CONCAT(DISTINCT m.mineral_name ORDER BY m.mineral_name SEPARATOR ', ') AS minerals,
                              COUNT(DISTINCT l.license_id) AS licenses
                       FROM deposits d
                       JOIN districts di ON di.district_id = d.district_id
                       JOIN regions r ON r.region_id = di.region_id
                       JOIN extraction_methods em ON em.method_id = d.method_id
                       LEFT JOIN deposit_minerals dm ON dm.deposit_id = d.deposit_id
                       LEFT JOIN minerals m ON m.mineral_id = dm.mineral_id
                       LEFT JOIN licenses l ON l.deposit_id = d.deposit_id
                       GROUP BY d.deposit_id, d.deposit_name, r.region_name, di.district_name,
                                em.method_name, d.status, d.discovery_year
                       ORDER BY r.region_name, d.deposit_name""")
    return render_template("reports.html", tables=TABLES, by_region=by_region, by_method=by_method,
                           iron=iron, summary=summary)


@app.template_filter("chart")
def chart_data(rows):
    return {"labels": [str(r["k"]) for r in rows], "values": [float(r["v"]) for r in rows]}


# ----------------------------------------------------------------------
# Шаблони
# ----------------------------------------------------------------------
BASE = """<!doctype html>
<html lang="uk"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{% block title %}Родовища корисних копалин{% endblock %}</title>
<style>
 :root{--bg:#f1f5f8;--card:#fff;--ink:#16252f;--muted:#5f7280;--main:#1f5668;--main2:#2f7f95;--line:#e2e9ee;--red:#c93a3a}
 *{box-sizing:border-box} body{margin:0;font-family:Segoe UI,Arial,sans-serif;background:var(--bg);color:var(--ink)}
 header{background:var(--main);color:#fff;padding:14px 24px} header a{color:#fff;text-decoration:none}
 header h1{margin:0;font-size:20px} header small{opacity:.8}
 nav{background:#fff;border-bottom:1px solid var(--line);padding:8px 24px;display:flex;flex-wrap:wrap;gap:6px}
 nav a{padding:6px 12px;border:1px solid var(--main);border-radius:6px;color:var(--main);text-decoration:none;font-size:13px}
 nav a.on,nav a:hover{background:var(--main);color:#fff}
 main{padding:20px 24px;max-width:1280px;margin:0 auto}
 .card{background:var(--card);border-radius:10px;box-shadow:0 1px 3px rgba(0,0,0,.08);margin-bottom:18px;overflow:hidden}
 .card>h2{margin:0;padding:11px 16px;background:var(--main);color:#fff;font-size:15px}
 .card .body{padding:16px}
 .grid{display:grid;gap:18px} .g4{grid-template-columns:repeat(auto-fit,minmax(200px,1fr))} .g2{grid-template-columns:repeat(auto-fit,minmax(420px,1fr))}
 .stat{background:#fff;border-radius:10px;padding:16px;box-shadow:0 1px 3px rgba(0,0,0,.08)}
 .stat b{display:block;font-size:30px;color:var(--main)} .stat span{color:var(--muted);font-size:13px}
 label{display:block;font-size:12px;font-weight:600;margin-bottom:4px}
 input,select{width:100%;padding:8px 10px;border:1px solid #c5d1d9;border-radius:6px;font-size:14px;background:#fff}
 .form{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:12px}
 .btn{display:inline-block;padding:8px 16px;border:0;border-radius:6px;background:var(--main);color:#fff;font-size:14px;cursor:pointer;text-decoration:none}
 .btn.sec{background:#e4ebf0;color:var(--ink)} .btn.red{background:var(--red)} .btn.sm{padding:4px 10px;font-size:12px}
 table{width:100%;border-collapse:collapse;font-size:13px} th{background:#eaf1f4;text-align:left;padding:8px 10px;border-bottom:2px solid var(--line)}
 td{padding:8px 10px;border-bottom:1px solid var(--line);vertical-align:middle} tr:hover td{background:#f8fbfc} td.num{text-align:right}
 .alert{padding:10px 14px;border-radius:8px;margin-bottom:14px;font-size:14px}
 .alert.success{background:#e2f5e9;color:#17653a;border:1px solid #b7e2c6} .alert.danger{background:#fde4e4;color:#9c1f1f;border:1px solid #f3b8b8}
 .actions{white-space:nowrap} .actions form{display:inline} .tools{display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;gap:12px}
 .tools input{max-width:320px} canvas{max-height:340px}
</style></head><body>
<header><a href="{{ url_for('index') }}"><h1>Інформаційна система «Родовища корисних копалин»</h1></a>
<small>Облік родовищ, запасів, дозволів та видобутку</small></header>
<nav>
 <a href="{{ url_for('index') }}" class="{{ 'on' if request.endpoint=='index' }}">Головна</a>
 {% for key, t in tables.items() %}<a href="{{ url_for('table_page', name=key) }}" class="{{ 'on' if name is defined and name==key }}">{{ t.title }}</a>{% endfor %}
 <a href="{{ url_for('reports') }}" class="{{ 'on' if request.endpoint=='reports' }}">Звіти</a>
</nav>
<main>
{% with msgs = get_flashed_messages(with_categories=true) %}{% for cat, m in msgs %}<div class="alert {{ cat }}">{{ m }}</div>{% endfor %}{% endwith %}
{% block content %}{% endblock %}
</main></body></html>"""

INDEX = """{% extends 'base.html' %}{% block content %}
<div class="grid g4" style="margin-bottom:18px">
{% for k, v in stats.items() %}<div class="stat"><b>{{ v }}</b><span>{{ k }}</span></div>{% endfor %}</div>
<div class="grid g2">
 <div class="card"><h2>Родовища за статусом</h2><div class="body"><canvas id="c1"></canvas></div></div>
 <div class="card"><h2>Кількість родовищ із видобутком за копалинами</h2><div class="body"><canvas id="c2"></canvas></div></div>
</div>
<div class="card"><h2>Швидкий доступ</h2><div class="body">
{% for key, t in tables.items() %}<a class="btn sec" style="margin:3px" href="{{ url_for('table_page', name=key) }}">{{ t.title }}</a>{% endfor %}
<a class="btn" style="margin:3px" href="{{ url_for('reports') }}">Звіти та діаграми</a></div></div>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js"></script>
<script>
const a={{ by_status|chart|tojson }}, b={{ prod|chart|tojson }};
const pal=['#1f5668','#d98e2b','#7aa8b6','#b5483a','#6a8f3c','#8c6bb1'];
new Chart(c1,{type:'doughnut',data:{labels:a.labels,datasets:[{data:a.values,backgroundColor:pal}]}});
new Chart(c2,{type:'bar',data:{labels:b.labels,datasets:[{label:'Родовищ',data:b.values,backgroundColor:'#2f7f95'}]},
 options:{plugins:{legend:{display:false}},scales:{y:{beginAtZero:true,ticks:{precision:0}}}}});
</script>{% endblock %}"""

TABLE = """{% extends 'base.html' %}
{% macro cell(r, c) -%}
 {%- if c.kind == 'fk' -%}{{ r[c.name ~ '__label'] }}
 {%- elif c.kind == 'dec' -%}{{ r[c.name]|fmt }}
 {%- else -%}{{ r[c.name] if r[c.name] is not none else '—' }}{%- endif -%}
{%- endmacro %}
{% block content %}
{% set editing = edit_pk is not none %}
<div class="card"><h2>{{ 'Редагувати: ' if editing else 'Додати: ' }}{{ cfg.title }}</h2><div class="body">
<form method="post" action="{{ url_for('save', name=name) }}">
 <input type="hidden" name="_mode" value="{{ 'edit' if editing else 'add' }}">
 {% if editing %}{% for k, v in edit_pk.items() %}<input type="hidden" name="_pk_{{ k }}" value="{{ v }}">{% endfor %}{% endif %}
 <div class="form">
 {% for c in cfg.cols %}
  {% set locked = editing and c.name in cfg.pk %}
  <div><label>{{ c.label }}{{ ' *' if c.required }}</label>
  {% if c.kind == 'fk' %}
   <select name="{{ c.name }}" {{ 'disabled' if locked }}><option value="">— оберіть —</option>
   {% for o in options[c.name] %}<option value="{{ o.id }}" {{ 'selected' if form_values.get(c.name)|string == o.id|string }}>{{ o.label }}</option>{% endfor %}</select>
   {% if locked %}<input type="hidden" name="{{ c.name }}" value="{{ form_values.get(c.name) }}">{% endif %}
  {% elif c.kind == 'enum' %}
   <select name="{{ c.name }}"><option value="">— оберіть —</option>
   {% for o in c.options %}<option {{ 'selected' if form_values.get(c.name) == o }}>{{ o }}</option>{% endfor %}</select>
  {% elif c.kind == 'date' %}<input type="date" name="{{ c.name }}" value="{{ form_values.get(c.name, '') }}">
  {% elif c.kind == 'int' %}<input type="number" step="1" name="{{ c.name }}" value="{{ form_values.get(c.name, '') }}">
  {% elif c.kind == 'dec' %}<input type="text" inputmode="decimal" name="{{ c.name }}" value="{{ form_values.get(c.name, '') }}" placeholder="наприклад, 1250,50">
  {% else %}<input type="text" name="{{ c.name }}" value="{{ form_values.get(c.name, '') }}">{% endif %}
  </div>
 {% endfor %}
 </div>
 <div style="margin-top:14px"><button class="btn" type="submit">Зберегти</button>
 <a class="btn sec" href="{{ url_for('table_page', name=name) }}">{{ 'Скасувати' if editing else 'Очистити форму' }}</a></div>
</form></div></div>

<div class="card"><h2>{{ cfg.title }} (записів: {{ rows|length }})</h2><div class="body">
<div class="tools"><input id="q" type="search" placeholder="Пошук у таблиці…"></div>
<table id="t"><thead><tr>
 {% for k in auto %}<th>ID</th>{% endfor %}
 {% for c in cfg.cols %}<th>{{ c.label.replace(' *','') }}</th>{% endfor %}<th>Дії</th></tr></thead><tbody>
{% for r in rows %}<tr>
 {% for k in auto %}<td>{{ r[k] }}</td>{% endfor %}
 {% for c in cfg.cols %}<td class="{{ 'num' if c.kind == 'dec' }}">{{ cell(r, c) }}</td>{% endfor %}
 <td class="actions">
  <a class="btn sec sm" href="{{ url_for('table_page', name=name, **pkargs(cfg, r)) }}">Редагувати</a>
  <form method="post" action="{{ url_for('delete', name=name) }}" onsubmit="return confirm('Видалити цей запис?')">
   {% for k in cfg.pk %}<input type="hidden" name="_pk_{{ k }}" value="{{ r[k] }}">{% endfor %}
   <button class="btn red sm" type="submit">Видалити</button></form></td></tr>
{% else %}<tr><td colspan="20">Записів немає.</td></tr>{% endfor %}
</tbody></table></div></div>
<script>
document.getElementById('q').addEventListener('input', function(){
  const s=this.value.toLowerCase();
  document.querySelectorAll('#t tbody tr').forEach(tr=>{tr.style.display=tr.textContent.toLowerCase().includes(s)?'':'none'});
});
</script>{% endblock %}"""

REPORTS = """{% extends 'base.html' %}{% block content %}
<div class="grid g2">
 <div class="card"><h2>Звіт «Родовища за областями»</h2><div class="body"><canvas id="c1"></canvas></div></div>
 <div class="card"><h2>Звіт «Родовища за способом видобутку»</h2><div class="body"><canvas id="c2"></canvas></div></div>
</div>
<div class="card"><h2>Звіт «Видобуток залізної руди за роками, млн т»</h2><div class="body"><canvas id="c3"></canvas></div></div>
<div class="card"><h2>Звіт «Зведена таблиця родовищ»</h2><div class="body"><table>
<thead><tr><th>Родовище</th><th>Область</th><th>Район</th><th>Спосіб видобутку</th><th>Статус</th><th>Рік відкриття</th><th>Копалини</th><th>Дозволів</th></tr></thead><tbody>
{% for r in summary %}<tr><td><b>{{ r.deposit_name }}</b></td><td>{{ r.region_name }}</td><td>{{ r.district_name }}</td><td>{{ r.method_name }}</td>
<td>{{ r.status }}</td><td>{{ r.discovery_year or '—' }}</td><td>{{ r.minerals or '—' }}</td><td>{{ r.licenses }}</td></tr>{% endfor %}
</tbody></table></div></div>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js"></script>
<script>
const a={{ by_region|chart|tojson }}, b={{ by_method|chart|tojson }}, c={{ iron|chart|tojson }};
const pal=['#1f5668','#d98e2b','#7aa8b6','#b5483a','#6a8f3c','#8c6bb1'];
new Chart(c1,{type:'bar',data:{labels:a.labels,datasets:[{label:'Родовищ',data:a.values,backgroundColor:'#2f7f95'}]},
 options:{plugins:{legend:{display:false}},scales:{y:{beginAtZero:true,ticks:{precision:0}}}}});
new Chart(c2,{type:'doughnut',data:{labels:b.labels,datasets:[{data:b.values,backgroundColor:pal}]}});
new Chart(c3,{type:'line',data:{labels:c.labels,datasets:[{label:'млн т',data:c.values,borderColor:'#1f5668',backgroundColor:'#1f566822',fill:true,tension:.25}]},
 options:{plugins:{legend:{display:false}}}});
</script>{% endblock %}"""

app.jinja_loader = DictLoader({"base.html": BASE, "index.html": INDEX, "table.html": TABLE, "reports.html": REPORTS})

if __name__ == "__main__":
    app.run(debug=False)
