import os
from datetime import date, timedelta

os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ["CRON_KEY"] = "k"
import pytest
from app import make_app, db, Supplier, Ticket, User


@pytest.fixture
def c():
    app = make_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:"})
    with app.app_context():
        db.session.add(Supplier(name="Shree Metals"))
        db.session.commit()
    cl = app.test_client()
    cl.post("/login", data={"name": "admin", "password": "admin123"})
    cl.app = app
    return cl


def d(n):
    return (date.today() + timedelta(days=n)).isoformat()


def new(c, **kw):
    data = dict(supplier="Shree Metals", owner="admin", category="Quality", priority="High",
                ref="PO-1", description="Rust on coils", due_on=d(5))
    data.update(kw)
    return c.post("/tickets/new", data=data)


def test_login_required():
    app = make_app({"TESTING": True})
    assert app.test_client().get("/").status_code == 302


def test_needs_due_date_and_not_past(c):
    assert new(c, due_on="").status_code == 400
    assert new(c, due_on=d(-1)).status_code == 400
    assert new(c, description=" ").status_code == 400
    assert new(c).status_code == 302


def test_close_rules(c):
    new(c)
    c.post("/tickets/1/close", data={"root_cause": "", "action_taken": "x", "closed_on": d(0)})
    with c.app.app_context():
        assert db.session.get(Ticket, 1).status == "Open"
    c.post("/tickets/1/close", data={"root_cause": "Bad storage", "action_taken": "Replaced",
                                     "closed_on": d(0)})
    with c.app.app_context():
        t = db.session.get(Ticket, 1)
        assert t.status == "Closed" and t.root_cause == "Bad storage"
        assert len(t.events) == 2


def test_close_date_in_future_refused(c):
    new(c)
    c.post("/tickets/1/close", data={"root_cause": "a", "action_taken": "b", "closed_on": d(3)})
    with c.app.app_context():
        assert db.session.get(Ticket, 1).status == "Open"


def test_extend_needs_reason_and_later_date(c):
    new(c)
    c.post("/tickets/1/extend", data={"due_on": d(9), "reason": ""})
    c.post("/tickets/1/extend", data={"due_on": d(2), "reason": "x"})
    with c.app.app_context():
        assert db.session.get(Ticket, 1).due_on == date.today() + timedelta(days=5)
    c.post("/tickets/1/extend", data={"due_on": d(9), "reason": "Supplier trip"})
    with c.app.app_context():
        t = db.session.get(Ticket, 1)
        assert t.due_on == date.today() + timedelta(days=9)
        assert any("Supplier trip" in e.text for e in t.events)


def test_overdue_and_scorecard(c):
    new(c)
    with c.app.app_context():
        t = db.session.get(Ticket, 1)
        t.due_on = date.today() - timedelta(days=3)
        db.session.commit()
        assert t.overdue_days == 3
    html = c.get("/").get_data(as_text=True)
    assert "Shree Metals" in html and "3 days" in html


def test_export_and_pages(c):
    new(c)
    r = c.get("/export.xlsx")
    assert r.status_code == 200 and r.data[:2] == b"PK"
    for u in ["/tickets", "/tickets?f=over", "/tickets/1", "/tickets/new", "/suppliers", "/users"]:
        assert c.get(u).status_code == 200, u


def test_non_admin_blocked(c):
    c.post("/users", data={"name": "ravi", "password": "secret1"})
    c.get("/logout")
    c.post("/login", data={"name": "ravi", "password": "secret1"})
    assert c.get("/users").status_code == 403


def test_reminder_key_and_once_a_day(c):
    assert c.get("/cron/reminders").status_code == 403
    assert c.get("/cron/reminders?key=k").status_code == 200
    assert c.get("/cron/reminders?key=k").get_data(as_text=True) == "already sent today"


def test_supplier_is_free_text(c):
    new(c, supplier="  New  Vendor Co ", description="a")
    new(c, supplier="new vendor co", description="b")
    new(c, supplier="shree metals", description="c")
    assert new(c, supplier="").status_code == 400
    with c.app.app_context():
        names = sorted(s.name for s in Supplier.query.all())
        assert names == ["New Vendor Co", "Shree Metals"]
        assert Ticket.query.count() == 3


def test_owner_is_free_text(c):
    new(c, owner="  Ravi   Patil ", description="a")
    new(c, owner="ravi patil", description="b")
    assert new(c, owner="").status_code == 400
    with c.app.app_context():
        ravi = User.query.filter(User.name == "Ravi Patil").all()
        assert len(ravi) == 1 and ravi[0].active is False
        assert Ticket.query.filter_by(owner_id=ravi[0].id).count() == 2
    c.post("/tickets/1/owner", data={"owner": "Sneha"})
    with c.app.app_context():
        assert db.session.get(Ticket, 1).owner.name == "Sneha"
    c.get("/logout")
    r = c.post("/login", data={"name": "Sneha", "password": "x"})
    assert r.status_code == 200 and b"Wrong name" in r.data


def test_owner_can_later_get_a_login(c):
    new(c, owner="Ravi")
    c.post("/users", data={"name": "ravi", "password": "secret1"})
    c.get("/logout")
    assert c.post("/login", data={"name": "Ravi", "password": "secret1"}).status_code == 302


def test_supplier_page_shows_everything(c):
    new(c, description="Rust on coils", ref="PO-77")
    c.post("/tickets/1/close", data={"root_cause": "Bad storage", "action_taken": "Replaced", "closed_on": d(0)})
    new(c, description="Second issue open")
    r = c.get("/suppliers/1")
    h = r.get_data(as_text=True)
    assert r.status_code == 200
    for x in ["Shree Metals", "Rust on coils", "PO-77", "Bad storage", "Replaced", "Second issue open", "Logged."]:
        assert x in h, x
    assert 'href="/suppliers/1"' in c.get("/").get_data(as_text=True)
    assert c.get("/suppliers/99").status_code == 404


def test_points_split_one_per_line():
    from app import split_points
    s = "1) Bill is already paid but they say pending 2) Invoice sent but no LR and receiving"
    assert split_points(s) == ["1) Bill is already paid but they say pending",
                               "2) Invoice sent but no LR and receiving"]
    assert split_points("first\r\n\r\nsecond") == ["first", "second"]
    assert split_points("Rs 12,400 short, 2 coils rusted") == ["Rs 12,400 short, 2 coils rusted"]
    assert split_points("") == []


def test_ticket_page_lists_points(c):
    new(c, description="1) Paid already 2) No LR sent")
    h = c.get("/tickets/1").get_data(as_text=True)
    assert "<p>1) Paid already</p>" in h and "<p>2) No LR sent</p>" in h
    assert "more points" in c.get("/tickets").get_data(as_text=True)


def test_double_submit_makes_one_ticket(c):
    r1 = new(c, description="Bills unpaid")
    r2 = new(c, description="Bills unpaid")
    assert r1.status_code == 302 and r2.status_code == 302 and r1.location == r2.location
    with c.app.app_context():
        assert Ticket.query.count() == 1
    new(c, description="A different issue")
    with c.app.app_context():
        assert Ticket.query.count() == 2


def test_admin_can_delete_ticket_user_cannot(c):
    new(c)
    new(c, description="other")
    assert c.post("/tickets/2/delete").status_code == 302
    with c.app.app_context():
        assert Ticket.query.count() == 1
    c.post("/users", data={"name": "ravi", "password": "secret1"})
    c.get("/logout")
    c.post("/login", data={"name": "ravi", "password": "secret1"})
    assert c.post("/tickets/1/delete").status_code == 403
    with c.app.app_context():
        assert Ticket.query.count() == 1
