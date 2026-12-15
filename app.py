import io
import os
import smtplib
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from functools import wraps

from flask import (Flask, abort, flash, redirect, render_template, request,
                   send_file, session, url_for)
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import check_password_hash, generate_password_hash

CATEGORIES = ["Quality", "Delivery", "Payment", "Price", "Documents", "Other"]
PRIORITIES = ["High", "Medium", "Low"]
OPEN_STATUSES = ["Open", "In progress", "Waiting on supplier"]


def make_app(config=None):
    app = Flask(__name__)
    here = os.path.dirname(os.path.abspath(__file__))
    db_url = os.environ.get("DATABASE_URL") or "sqlite:///" + os.path.join(here, "tickets.db").replace("\\", "/")
    for prefix in ("postgres://", "postgresql://"):
        if db_url.startswith(prefix):
            db_url = "postgresql+psycopg://" + db_url[len(prefix):]
    app.config.update(
        SQLALCHEMY_DATABASE_URI=db_url,
        SQLALCHEMY_ENGINE_OPTIONS={"pool_pre_ping": True},
        SECRET_KEY=os.environ.get("SECRET_KEY", "dev-only-change-me"),
    )
    if config:
        app.config.update(config)
    db.init_app(app)
    register(app)
    with app.app_context():
        db.create_all()
        seed()
    return app


db = SQLAlchemy()


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), default="")
    password_hash = db.Column(db.String(255), nullable=False)
    is_admin = db.Column(db.Boolean, default=False)
    active = db.Column(db.Boolean, default=True)


class Supplier(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), unique=True, nullable=False)
    contact = db.Column(db.String(120), default="")
    active = db.Column(db.Boolean, default=True)


class Ticket(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    supplier_id = db.Column(db.Integer, db.ForeignKey("supplier.id"), nullable=False)
    owner_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    raised_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    category = db.Column(db.String(30), nullable=False)
    priority = db.Column(db.String(10), default="Medium")
    ref = db.Column(db.String(60), default="")
    description = db.Column(db.Text, nullable=False)
    raised_on = db.Column(db.Date, nullable=False)
    due_on = db.Column(db.Date, nullable=False)
    status = db.Column(db.String(30), default="Open")
    root_cause = db.Column(db.Text)
    action_taken = db.Column(db.Text)
    closed_on = db.Column(db.Date)
    supplier = db.relationship("Supplier")
    owner = db.relationship("User", foreign_keys=[owner_id])
    raised_by = db.relationship("User", foreign_keys=[raised_by_id])
    events = db.relationship("Event", backref="ticket", order_by="Event.at",
                             cascade="all, delete-orphan")

    @property
    def code(self):
        return "T-%04d" % self.id

    @property
    def is_closed(self):
        return self.status == "Closed"

    @property
    def overdue_days(self):
        if self.is_closed or self.due_on >= date.today():
            return 0
        return (date.today() - self.due_on).days

    @property
    def days_left(self):
        return (self.due_on - date.today()).days

    @property
    def days_to_close(self):
        return (self.closed_on - self.raised_on).days if self.closed_on else None


class Event(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    ticket_id = db.Column(db.Integer, db.ForeignKey("ticket.id"), nullable=False)
    at = db.Column(db.DateTime, default=datetime.now)
    who = db.Column(db.String(80))
    text = db.Column(db.Text)


class ReminderLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    day = db.Column(db.Date, unique=True)


def seed():
    if User.query.count() == 0:
        pw = os.environ.get("ADMIN_PASSWORD", "admin123")
        db.session.add(User(name="admin", password_hash=generate_password_hash(pw),
                            is_admin=True))
        db.session.commit()


def log(ticket, text):
    db.session.add(Event(ticket=ticket, who=session.get("user_name", "system"), text=text))


def owner_for(name):
    """Find a person by typed name (any case) or add them as an owner-only contact who cannot log in."""
    name = " ".join((name or "").split())
    u = User.query.filter(db.func.lower(User.name) == name.lower()).first()
    if not u:
        u = User(name=name, password_hash=generate_password_hash(os.urandom(16).hex()),
                 active=False)
        db.session.add(u)
        db.session.flush()
    return u


def split_points(text):
    """Break an issue description into one point per line: new lines, or inline 1) 2) / 1. 2. numbering."""
    import re
    out = []
    for line in (text or "").replace("\r", "").split("\n"):
        line = line.strip()
        if not line:
            continue
        parts = re.split(r"(?:(?<=\s)|^)(?=\d{1,2}[\)\.]\s)", line)
        out.extend(p.strip() for p in parts if p.strip())
    return out


def parse_date(s):
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


def login_required(admin=False):
    def deco(f):
        @wraps(f)
        def inner(*a, **k):
            if "user_id" not in session:
                return redirect(url_for("login"))
            if admin and not session.get("is_admin"):
                abort(403)
            return f(*a, **k)
        return inner
    return deco


def send_mail(to, subject, body):
    host = os.environ.get("MAIL_SERVER")
    if not host or not to:
        return False
    msg = EmailMessage()
    msg["From"] = os.environ.get("MAIL_FROM", os.environ.get("MAIL_USERNAME", ""))
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    with smtplib.SMTP(host, int(os.environ.get("MAIL_PORT", 587)), timeout=20) as s:
        s.starttls()
        if os.environ.get("MAIL_USERNAME"):
            s.login(os.environ["MAIL_USERNAME"], os.environ.get("MAIL_PASSWORD", ""))
        s.send_message(msg)
    return True


def open_tickets():
    return Ticket.query.filter(Ticket.status != "Closed")


def register(app):
    app.add_template_filter(split_points, "points")

    @app.context_processor
    def inject():
        return dict(today=date.today(), CATEGORIES=CATEGORIES,
                    session=session)

    @app.route("/ping")
    def ping():
        return "ok"

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            u = User.query.filter_by(name=request.form.get("name", "").strip(),
                                     active=True).first()
            if u and check_password_hash(u.password_hash, request.form.get("password", "")):
                session.update(user_id=u.id, user_name=u.name, is_admin=bool(u.is_admin))
                return redirect(url_for("dashboard"))
            flash("Wrong name or password.", "err")
        return render_template("login.html")

    @app.route("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.route("/")
    @login_required()
    def dashboard():
        op = open_tickets().all()
        closed = Ticket.query.filter_by(status="Closed").all()
        overdue = [t for t in op if t.overdue_days]
        done = [t.days_to_close for t in closed]
        avg = round(sum(done) / len(done)) if done else 0
        by_owner = {}
        for t in overdue:
            by_owner[t.owner.name] = by_owner.get(t.owner.name, 0) + 1
        return render_template("dashboard.html", n_open=len(op), n_over=len(overdue),
                               n_closed=len(closed), avg=avg, by_owner=by_owner,
                               score=scorecard(), overdue=sorted(overdue, key=lambda t: -t.overdue_days))

    @app.route("/tickets")
    @login_required()
    def tickets():
        q = Ticket.query
        f = request.args.get("f", "open")
        if f == "open":
            q = q.filter(Ticket.status != "Closed")
        elif f == "closed":
            q = q.filter_by(status="Closed")
        if request.args.get("supplier"):
            q = q.filter_by(supplier_id=int(request.args["supplier"]))
        if request.args.get("owner"):
            q = q.filter_by(owner_id=int(request.args["owner"]))
        rows = q.order_by(Ticket.due_on).all()
        if f == "over":
            rows = [t for t in rows if t.overdue_days]
        return render_template("tickets.html", rows=rows, f=f,
                               suppliers=Supplier.query.order_by(Supplier.name).all(),
                               users=User.query.order_by(User.name).all())

    @app.route("/tickets/new", methods=["GET", "POST"])
    @login_required()
    def new_ticket():
        suppliers = Supplier.query.filter_by(active=True).order_by(Supplier.name).all()
        users = User.query.order_by(User.name).all()
        if request.method == "POST":
            f = request.form
            due = parse_date(f.get("due_on"))
            err = None
            sname = " ".join(f.get("supplier", "").split())
            if not sname:
                err = "Type the supplier name."
            elif not f.get("description", "").strip():
                err = "Describe the issue."
            elif not f.get("owner", "").strip():
                err = "Type the owner's name."
            elif f.get("category") not in CATEGORIES:
                err = "Choose a category."
            elif not due:
                err = "A target close date is required."
            elif due < date.today():
                err = "Target date can't be in the past."
            if err:
                flash(err, "err")
                return render_template("new.html", suppliers=suppliers, users=users,
                                       priorities=PRIORITIES, f=f), 400
            sup = Supplier.query.filter(db.func.lower(Supplier.name) == sname.lower()).first()
            if not sup:
                sup = Supplier(name=sname)
                db.session.add(sup)
                db.session.flush()
            owner = owner_for(f["owner"])
            desc = f["description"].strip()
            for old in Ticket.query.filter_by(supplier_id=sup.id, owner_id=owner.id,
                                              raised_by_id=session["user_id"], due_on=due,
                                              description=desc).all():
                if old.events and (datetime.now() - old.events[0].at).total_seconds() < 300:
                    db.session.commit()
                    flash("This issue was just logged as %s. No second copy was made." % old.code, "ok")
                    return redirect(url_for("ticket", tid=old.id))
            t = Ticket(supplier_id=sup.id, owner_id=owner.id,
                       raised_by_id=session["user_id"], category=f["category"],
                       priority=f.get("priority", "Medium"), ref=f.get("ref", "").strip(),
                       description=f["description"].strip(), raised_on=date.today(),
                       due_on=due)
            db.session.add(t)
            db.session.flush()
            log(t, "Logged. Owner %s, target %s." % (t.owner.name, due.strftime("%d %b %Y")))
            db.session.commit()
            flash("Ticket %s logged." % t.code, "ok")
            return redirect(url_for("ticket", tid=t.id))
        return render_template("new.html", suppliers=suppliers, users=users,
                               priorities=PRIORITIES, f={})

    @app.route("/tickets/<int:tid>")
    @login_required()
    def ticket(tid):
        t = db.session.get(Ticket, tid) or abort(404)
        return render_template("ticket.html", t=t, statuses=OPEN_STATUSES,
                               users=User.query.order_by(User.name).all())

    @app.route("/tickets/<int:tid>/status", methods=["POST"])
    @login_required()
    def set_status(tid):
        t = db.session.get(Ticket, tid) or abort(404)
        s = request.form.get("status")
        if t.is_closed or s not in OPEN_STATUSES:
            abort(400)
        if s != t.status:
            log(t, "Status %s to %s." % (t.status, s))
            t.status = s
        note = request.form.get("note", "").strip()
        if note:
            log(t, "Note: " + note)
        db.session.commit()
        return redirect(url_for("ticket", tid=tid))

    @app.route("/tickets/<int:tid>/owner", methods=["POST"])
    @login_required()
    def set_owner(tid):
        t = db.session.get(Ticket, tid) or abort(404)
        if not request.form.get("owner", "").strip():
            flash("Type the new owner's name.", "err")
            return redirect(url_for("ticket", tid=tid))
        u = owner_for(request.form["owner"])
        if not t.is_closed and u.id != t.owner_id:
            log(t, "Owner %s to %s." % (t.owner.name, u.name))
            t.owner_id = u.id
            db.session.commit()
        return redirect(url_for("ticket", tid=tid))

    @app.route("/tickets/<int:tid>/extend", methods=["POST"])
    @login_required()
    def extend(tid):
        t = db.session.get(Ticket, tid) or abort(404)
        new = parse_date(request.form.get("due_on"))
        reason = request.form.get("reason", "").strip()
        if t.is_closed:
            abort(400)
        if not new or new <= t.due_on:
            flash("New date must be later than %s." % t.due_on.strftime("%d %b %Y"), "err")
        elif not reason:
            flash("A reason is required to move the date.", "err")
        else:
            log(t, "Target moved %s to %s. Reason: %s" % (
                t.due_on.strftime("%d %b %Y"), new.strftime("%d %b %Y"), reason))
            t.due_on = new
            db.session.commit()
            flash("Target date moved.", "ok")
        return redirect(url_for("ticket", tid=tid))

    @app.route("/tickets/<int:tid>/close", methods=["POST"])
    @login_required()
    def close(tid):
        t = db.session.get(Ticket, tid) or abort(404)
        f = request.form
        closed = parse_date(f.get("closed_on"))
        rc, act = f.get("root_cause", "").strip(), f.get("action_taken", "").strip()
        if t.is_closed:
            abort(400)
        if not rc or not act or not closed:
            flash("Root cause, action taken and closed date are all required.", "err")
        elif closed < t.raised_on or closed > date.today():
            flash("Closed date must be between the raised date and today.", "err")
        else:
            t.status, t.closed_on, t.root_cause, t.action_taken = "Closed", closed, rc, act
            log(t, "Closed on %s. Root cause: %s. Action: %s" % (
                closed.strftime("%d %b %Y"), rc, act))
            db.session.commit()
            flash("Ticket closed.", "ok")
        return redirect(url_for("ticket", tid=tid))

    @app.route("/suppliers", methods=["GET", "POST"])
    @login_required(admin=True)
    def suppliers():
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            if not name:
                flash("Enter a supplier name.", "err")
            elif Supplier.query.filter_by(name=name).first():
                flash("That supplier already exists.", "err")
            else:
                db.session.add(Supplier(name=name, contact=request.form.get("contact", "").strip()))
                db.session.commit()
                flash("Supplier added.", "ok")
            return redirect(url_for("suppliers"))
        return render_template("suppliers.html", rows=Supplier.query.order_by(Supplier.name).all())

    @app.route("/tickets/<int:tid>/delete", methods=["POST"])
    @login_required(admin=True)
    def delete_ticket(tid):
        t = db.session.get(Ticket, tid) or abort(404)
        code, sid = t.code, t.supplier_id
        db.session.delete(t)
        db.session.commit()
        flash("Ticket %s deleted." % code, "ok")
        return redirect(url_for("supplier_detail", sid=sid))

    @app.route("/suppliers/<int:sid>")
    @login_required()
    def supplier_detail(sid):
        s = db.session.get(Supplier, sid) or abort(404)
        ts = Ticket.query.filter_by(supplier_id=sid).all()
        opened = sorted([t for t in ts if not t.is_closed], key=lambda t: t.due_on)
        closed = sorted([t for t in ts if t.is_closed], key=lambda t: t.closed_on, reverse=True)
        done = [t.days_to_close for t in closed]
        stats = dict(total=len(ts), open=len(opened),
                     overdue=len([t for t in opened if t.overdue_days]), closed=len(closed),
                     avg=round(sum(done) / len(done)) if done else "-")
        return render_template("supplier.html", s=s, opened=opened, closed=closed, stats=stats)

    @app.route("/users", methods=["GET", "POST"])
    @login_required(admin=True)
    def users():
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            pw = request.form.get("password", "")
            if not name or len(pw) < 6:
                flash("Enter a name and a password of 6 or more characters.", "err")
            elif User.query.filter(db.func.lower(User.name) == name.lower(), User.active.is_(True)).first():
                flash("That user already exists.", "err")
            elif User.query.filter(db.func.lower(User.name) == name.lower()).first():
                u = User.query.filter(db.func.lower(User.name) == name.lower()).first()
                u.active, u.email = True, request.form.get("email", "").strip()
                u.password_hash = generate_password_hash(pw)
                u.is_admin = bool(request.form.get("is_admin"))
                db.session.commit()
                flash("Login created for an existing owner name.", "ok")
            else:
                db.session.add(User(name=name, email=request.form.get("email", "").strip(),
                                    password_hash=generate_password_hash(pw),
                                    is_admin=bool(request.form.get("is_admin"))))
                db.session.commit()
                flash("User added.", "ok")
            return redirect(url_for("users"))
        return render_template("users.html", rows=User.query.order_by(User.name).all())

    @app.route("/export.xlsx")
    @login_required()
    def export():
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.title = "Tickets"
        ws.append(["Ticket", "Supplier", "Category", "Priority", "PO/GRN ref", "Issue", "Owner",
                   "Raised by", "Raised on", "Target date", "Status", "Days overdue",
                   "Closed on", "Days to close", "Root cause", "Action taken"])
        for t in Ticket.query.order_by(Ticket.id).all():
            ws.append([t.code, t.supplier.name, t.category, t.priority, t.ref, t.description,
                       t.owner.name, t.raised_by.name, t.raised_on, t.due_on, t.status,
                       t.overdue_days, t.closed_on, t.days_to_close, t.root_cause, t.action_taken])
        ws2 = wb.create_sheet("Supplier scorecard")
        ws2.append(["Supplier", "Tickets", "Open", "Overdue", "Avg days to close"])
        for r in scorecard():
            ws2.append([r["name"], r["total"], r["open"], r["overdue"], r["avg"]])
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        return send_file(buf, as_attachment=True, download_name="supplier_tickets.xlsx",
                         mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    @app.route("/cron/reminders")
    def reminders():
        key = os.environ.get("CRON_KEY")
        if not key or request.args.get("key") != key:
            abort(403)
        today = date.today()
        if ReminderLog.query.filter_by(day=today).first():
            return "already sent today"
        soon = today + timedelta(days=2)
        per_user, sent = {}, 0
        for t in open_tickets().all():
            if t.due_on <= soon:
                per_user.setdefault(t.owner, []).append(t)
        for u, items in per_user.items():
            lines = ["%s | %s | %s | %s" % (
                t.code, t.supplier.name, t.description[:60],
                ("OVERDUE %d days" % t.overdue_days) if t.overdue_days else
                "due %s" % t.due_on.strftime("%d %b")) for t in items]
            try:
                if send_mail(u.email, "Supplier tickets: %d need attention" % len(items),
                             "Hello %s,\n\n%s\n\nUpdate or close them in the ticket app."
                             % (u.name, "\n".join(lines))):
                    sent += 1
            except Exception as e:
                app.logger.error("mail to %s failed: %s", u.name, e)
        mgr = os.environ.get("MANAGER_EMAIL")
        over = [t for t in open_tickets().all() if t.overdue_days]
        if mgr and over:
            body = "\n".join("%s | %s | %s | owner %s | %d days overdue" % (
                t.code, t.supplier.name, t.description[:50], t.owner.name, t.overdue_days)
                for t in sorted(over, key=lambda t: -t.overdue_days))
            try:
                send_mail(mgr, "Overdue supplier tickets: %d" % len(over), body)
            except Exception as e:
                app.logger.error("manager mail failed: %s", e)
        db.session.add(ReminderLog(day=today))
        db.session.commit()
        return "sent %d" % sent


def scorecard():
    rows = []
    for s in Supplier.query.order_by(Supplier.name).all():
        ts = Ticket.query.filter_by(supplier_id=s.id).all()
        done = [t.days_to_close for t in ts if t.is_closed]
        rows.append(dict(id=s.id, name=s.name, total=len(ts),
                         open=len([t for t in ts if not t.is_closed]),
                         overdue=len([t for t in ts if t.overdue_days]),
                         avg=round(sum(done) / len(done)) if done else ""))
    return rows


app = make_app()

if __name__ == "__main__":
    app.run(debug=True)
