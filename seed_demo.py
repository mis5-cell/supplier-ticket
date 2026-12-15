"""Local demo data only. Do not run against the live database."""
from datetime import date, timedelta as td

from app import app, db, Supplier, Ticket, User, Event

with app.app_context():
    if Supplier.query.count():
        raise SystemExit("Suppliers already exist; refusing to seed.")
    names = ["Shree Metals", "Apex Packaging", "Kalyani Zinc", "Orient Lubricants", "Rapid Freight"]
    for n in names:
        db.session.add(Supplier(name=n))
    db.session.commit()
    today = date.today()

    def add(sid, cat, desc, ago, due, status="Open", pri="Medium", closed=None):
        t = Ticket(supplier_id=sid, owner_id=1, raised_by_id=1, category=cat, description=desc,
                   priority=pri, ref="PO-44%02d" % sid, raised_on=today - td(days=ago),
                   due_on=today + td(days=due), status=status)
        if closed is not None:
            t.closed_on = today - td(days=closed)
            t.root_cause, t.action_taken = "Transit damage", "Claim raised with transporter"
        db.session.add(t)
        db.session.flush()
        db.session.add(Event(ticket_id=t.id, who="admin", text="Logged."))
        if closed is not None:
            db.session.add(Event(ticket_id=t.id, who="admin", text="Closed. Root cause: Transit damage."))

    add(1, "Quality", "Rust patches on 2 wire rod coils", 13, -4, pri="High")
    add(2, "Delivery", "Cartons delivered 6 days late", 11, 4, "Waiting on supplier")
    add(3, "Payment", "Short payment dispute of Rs 12,400", 8, 1, "In progress", "High")
    add(4, "Documents", "Test certificate missing with batch", 5, -1, pri="Low")
    add(5, "Delivery", "Truck arrived with seal broken", 20, 0, "Open", "High", closed=None)
    add(5, "Delivery", "Wrong material challan", 25, -10, "Closed", closed=12)
    add(1, "Price", "Rate differs from PO", 30, -20, "Closed", closed=22)
    db.session.commit()
    print("Demo data added.")
