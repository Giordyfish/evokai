"""One call of ``ui_show`` per component, with invented data: the server's tests check them, and
what comes out (``clients/ui/test/components.json``) is what the interface's tests draw."""

from __future__ import annotations

from typing import Any

COL = "https://files.app.example/"
SAMPLES: dict[str, dict[str, Any]] = {
    "box": {
        "title": "Why the order is late",
        "subtitle": "OR-2048",
        "text": "The kiln stopped on Tuesday.\n\nTwo lines out of three are ready.",
        "children": [
            {
                "component": "status",
                "props": {
                    "items": [
                        {"label": "Bowls", "status": {"label": "Ready", "tone": "good"}},
                        {"label": "Cups", "status": {"label": "In the kiln", "tone": "progress"}},
                    ]
                },
            },
            {"component": "divider", "props": {"label": "Next"}},
            "The cups leave on Friday.",
        ],
        "note": "From the production log",
    },
    "grid": {
        "title": "December",
        "children": [
            {"component": "figure", "props": {"label": "Orders", "value": 146, "previous": 128}},
            {"component": "figure", "props": {"label": "Returns", "value": 3, "better": "down"}},
            {
                "component": "figure",
                "props": {"label": "Sales", "value": 41250.5, "unit": "EUR", "previous": 37800},
            },
        ],
    },
    "tabs": {
        "title": "Delivery terms",
        "tabs": [
            {"label": "Italy", "text": "Two working days, free above 300 euros."},
            {"label": "Europe", "text": "Four to six working days."},
            {
                "label": "Costs",
                "children": [
                    {
                        "component": "table",
                        "props": {
                            "columns": [
                                {"key": "zone", "label": "Zone"},
                                {"key": "cost", "label": "Cost", "type": "number", "unit": "EUR"},
                            ],
                            "rows": [
                                {"zone": "Italy", "cost": 9.5},
                                {"zone": "Europe", "cost": 24},
                            ],
                        },
                    }
                ],
            },
        ],
    },
    "carousel": {
        "title": "Similar products",
        "items": [
            {
                "title": "Selce bowl",
                "text": "Stoneware, 16 cm",
                "image": COL + "bowl.jpg",
                "value": 8.4,
                "unit": "EUR",
                "url": "/products/selce",
            },
            {"title": "Nebbia cup", "text": "Porcelain", "value": 6.9, "unit": "EUR"},
            {"title": "Ardesia plate", "value": 11.2, "unit": "EUR"},
        ],
    },
    "dialog": {
        "title": "Return terms",
        "subtitle": "Version of March 2026",
        "button": "Read the terms",
        "text": "Goods can be returned within 30 days.\n\nCustom pieces cannot be returned.",
    },
    "divider": {"label": "January"},
    "table": {
        "title": "Customers",
        "subtitle": "Last quarter",
        "columns": [
            {"key": "name", "label": "Customer"},
            {"key": "orders", "label": "Orders", "type": "number"},
            {"key": "sales", "label": "Sales", "type": "number", "unit": "EUR"},
            {"key": "change", "label": "Change", "type": "change"},
            {"key": "last", "label": "Last order", "type": "date"},
            {"key": "state", "label": "State", "type": "status"},
        ],
        "rows": [
            {
                "name": "Miralago Hotel",
                "orders": 14,
                "sales": 9840,
                "change": 12,
                "last": "2026-12-22",
                "state": {"label": "Regular", "tone": "good"},
            },
            {
                "name": "Porto Restaurant",
                "orders": 9,
                "sales": 5210.4,
                "change": -4.5,
                "last": "2026-12-18",
                "state": "To call",
            },
            {"name": "Fiordaliso Shop", "orders": 6, "sales": 3120, "change": 0, "last": None},
        ],
        "sort": "sales",
        "descending": True,
    },
    "list": {
        "title": "To prepare today",
        "items": [
            {
                "title": "OR-2049",
                "detail": "Porto Restaurant",
                "value": "486.20 euros",
                "status": {"label": "Urgent", "tone": "problem"},
                "url": "/orders/2049",
            },
            {"title": "OR-2050", "detail": "Tre Archi Cafe", "status": "New"},
            {"title": "OR-2051"},
            {"title": "OR-2052"},
            {"title": "OR-2053"},
            {"title": "OR-2054", "detail": "Waiting for the glaze"},
        ],
    },
    "chart": {
        "type": "line",
        "title": "Sales by month",
        "unit": "eur",
        "points": [
            {"label": "Oct", "value": 31200},
            {"label": "Nov", "value": 37800},
            {"label": "Dec", "value": 41250},
        ],
    },
    "map": {
        "title": "Tomorrow's deliveries",
        "points": [
            {
                "label": "Warehouse",
                "lat": 45.4642,
                "lon": 9.19,
                "detail": "Via dei Forni 3",
                "time": "8:00",
            },
            {"label": "Miralago Hotel", "lat": 45.81, "lon": 9.085, "time": "9:30"},
            {"label": "Porto Restaurant", "lat": 45.985, "lon": 9.257, "time": "11:00"},
        ],
        "route": True,
    },
    "card": {
        "title": "OR-2048",
        "subtitle": "Le Querce Restaurant",
        "status": {"label": "In preparation", "tone": "progress"},
        "fields": [
            {"label": "Placed", "value": "28 December 2026"},
            {"label": "Lines", "value": "3"},
        ],
        "actions": [
            {"label": "Open the order", "url": "/orders/2048", "style": "primary"},
            {"label": "Copy the number", "copy_text": "OR-2048"},
            {"label": "Tell me why it is late"},
        ],
    },
    "status": {
        "title": "Systems",
        "items": [
            {"label": "Orders", "status": {"label": "Working", "tone": "good"}},
            {"label": "Warehouse", "status": {"label": "Slow", "tone": "attention"}},
            {"label": "Invoices", "status": {"label": "Stopped", "tone": "problem"}},
            {"label": "Backup", "status": "Not planned"},
        ],
    },
    "form": {
        "title": "Book a visit",
        "subtitle": "We confirm within a day",
        "fields": [
            {"name": "company", "label": "Company", "required": True, "value": "Miralago Hotel"},
            {"name": "email", "label": "E-mail", "type": "email", "required": True},
            {
                "name": "people",
                "label": "People",
                "type": "number",
                "min": 1,
                "max": 12,
                "value": 2,
            },
            {"name": "day", "label": "Day", "type": "date", "min": "2027-01-04", "required": True},
            {
                "name": "place",
                "label": "Place",
                "type": "choice",
                "options": ["Showroom", "Factory"],
                "value": "Factory",
            },
            {
                "name": "topics",
                "label": "Topics",
                "type": "choices",
                "options": ["Bowls", "Plates", "Glazes"],
                "value": ["Plates"],
            },
            {"name": "notes", "label": "Notes", "type": "long_text", "hint": "Allergies, parking"},
            {"name": "lunch", "label": "We stay for lunch", "type": "checkbox"},
        ],
        "submit": "Ask for the visit",
    },
    "text_field": {
        "label": "Discount code",
        "hint": "Two letters, a dash and four digits",
        "max_length": 7,
        "submit": "Use it",
    },
    "long_text": {
        "label": "Message to the customer",
        "value": "Good morning,\nyour order leaves tomorrow.",
        "max_length": 600,
    },
    "single_choice": {
        "label": "Which supplier?",
        "options": [
            {"label": "Olmo Boxes", "detail": "Three days", "note": "412 euros"},
            {"label": "Betulla Packaging", "detail": "One week", "note": "388 euros"},
        ],
        "value": "Olmo Boxes",
        "submit": "Choose",
    },
    "multiple_choice": {
        "label": "What goes in the report?",
        "options": ["Sales", "Returns", "Stock"],
        "values": ["Sales"],
    },
    "slider": {
        "label": "Discount",
        "min": 0,
        "max": 30,
        "step": 1,
        "value": 10,
        "unit": "%",
        "results": [
            {"label": "The customer pays", "amount": 486.2, "apply": "discount", "unit": "EUR"}
        ],
        "submit": "Apply",
    },
    "date_time": {
        "label": "When should the courier come?",
        "type": "datetime",
        "min": "2027-01-04",
        "max": "2027-01-29",
        "slots": ["09:00", {"time": "11:30", "taken": True}, "15:00"],
        "submit": "Book",
    },
    "button": {
        "title": "OR-2048 is ready",
        "actions": [
            {"label": "Call the courier", "style": "primary"},
            {"label": "Track it", "url": "https://files.app.example/track/2048"},
            {"label": "Cancel the order", "style": "danger"},
        ],
    },
    "image": {
        "url": COL + "shelf.jpg",
        "alt": "Bowls drying on a shelf",
        "caption": "Taken this morning",
    },
    "gallery": {
        "title": "New glazes",
        "images": [
            {"url": COL + "a.jpg", "alt": "Fog glaze"},
            {"url": COL + "b.jpg", "alt": "Slate glaze"},
            {"url": COL + "c.jpg", "alt": "Moss glaze"},
        ],
    },
    "video": {
        "url": COL + "kiln.webm",
        "title": "Loading the kiln",
        "caption": "40 seconds, no sound",
        "poster": COL + "kiln.jpg",
    },
    "audio": {
        "url": COL + "call.webm",
        "title": "Call from Miralago Hotel",
        "transcript": "Good morning, could you add six cups?",
    },
    "figure": {
        "label": "Sales in December",
        "value": 41250.5,
        "unit": "EUR",
        "previous": 37800,
        "note": "against November",
    },
    "indicators": {
        "title": "This week",
        "items": [
            {"label": "Orders", "value": 38, "previous": 31},
            {"label": "Average order", "value": 282.4, "unit": "EUR", "previous": 290},
            {"label": "Late", "value": 2, "previous": 5, "better": "down"},
            {"label": "In stock", "value": 97.5, "unit": "%"},
        ],
    },
    "goal": {
        "label": "Sales of the quarter",
        "value": 110250,
        "target": 125000,
        "minimum": 100000,
        "unit": "EUR",
    },
    "sparkline": {
        "title": "Best sellers",
        "unit": "pieces",
        "items": [
            {"label": "Selce bowl", "values": [120, 132, 128, 151, 180]},
            {"label": "Nebbia cup", "values": [90, 84, 80, 71, 66]},
            {"label": "Moss vase", "values": [0, 4, 9]},
        ],
    },
    "traffic_light": {
        "title": "Stock",
        "items": [
            {"label": "Selce bowl", "detail": "540 pieces", "state": "good", "note": "Enough"},
            {"label": "Nebbia cup", "detail": "40 pieces", "state": "attention", "note": "Low"},
            {"label": "Boxes", "detail": "0 pieces", "state": "problem", "note": "Finished"},
        ],
        "actions": [{"label": "Order the boxes"}],
    },
    "comparison": {
        "title": "Two suppliers",
        "columns": ["Olmo", "Betulla"],
        "rows": [
            {"label": "Price", "values": ["412 euros", "388 euros"], "best": "Betulla"},
            {"label": "Delivery", "values": ["3 days", "7 days"], "best": "Olmo"},
            {"label": "Minimum order", "values": ["500", "500"]},
        ],
    },
    "before_after": {
        "title": "What changes in the order",
        "changes": [
            {"label": "Cups", "before": "120", "after": "160"},
            {"label": "Delivery", "before": "8 January", "after": "12 January"},
        ],
        "before_image": COL + "before.jpg",
        "after_image": COL + "after.jpg",
        "alt": "The shelf before and after",
        "actions": [{"label": "Change it", "style": "primary"}],
    },
    "pros_cons": {
        "title": "A second kiln",
        "pros": ["Double the pieces a week", "No stop for repairs"],
        "cons": ["Six months to pay back"],
    },
    "ranking": {
        "title": "Best sellers",
        "measures": [{"label": "Pieces", "unit": "pieces"}, {"label": "Sales", "unit": "EUR"}],
        "items": [
            {"label": "Selce bowl", "values": [711, 5972.4]},
            {"label": "Nebbia cup", "values": [391, 2697.9]},
            {"label": "Ardesia plate", "values": [402, 4502.4]},
        ],
    },
    "rating": {
        "title": "Selce bowl",
        "distribution": [
            {"stars": 5, "count": 31},
            {"stars": 4, "count": 12},
            {"stars": 2, "count": 2},
        ],
        "ask": "How do you like it?",
    },
    "steps": {
        "title": "Your return",
        "steps": [
            {"label": "Asked", "note": "28 December", "state": "done"},
            {"label": "Picked up", "state": "current"},
            {"label": "Refunded"},
        ],
    },
    "timeline": {
        "title": "OR-2048",
        "events": [
            {"when": "2026-12-28", "title": "Order placed"},
            {"when": "2026-12-30T14:20", "title": "In the kiln", "detail": "Second firing"},
        ],
    },
    "calendar": {
        "title": "January",
        "events": [
            {"date": "2027-01-04", "title": "Miralago Hotel", "time": "9:00 - 11:00"},
            {"date": "2027-01-12", "title": "Porto Restaurant", "detail": "Tasting"},
            {"date": "2027-01-04", "title": "Courier"},
        ],
    },
    "gantt": {
        "title": "Spring collection",
        "tasks": [
            {"label": "Prototypes", "start": "2027-01-11", "end": "2027-01-29", "progress": 40},
            {
                "label": "Glazes",
                "start": "2027-01-18",
                "end": "2027-02-12",
                "important": True,
                "note": "If it slips, the launch slips",
            },
            {"label": "Launch", "start": "2027-03-22", "end": "2027-03-22"},
        ],
    },
    "kanban": {
        "title": "Orders",
        "movable": True,
        "columns": [
            {
                "title": "To prepare",
                "cards": [
                    {"title": "OR-2049", "detail": "Porto Restaurant", "value": "486.20 euros"},
                    {"title": "OR-2050", "detail": "Tre Archi Cafe"},
                ],
            },
            {"title": "In preparation", "cards": [{"title": "OR-2048"}]},
            {"title": "Shipped"},
        ],
    },
    "document": {
        "title": "Quote PV-118",
        "subtitle": "Le Querce Restaurant",
        "currency": "EUR",
        "lines": [
            {
                "description": "Selce bowl",
                "detail": "Fog glaze",
                "quantity": 120,
                "unit_price": 8.4,
                "discount_percent": 10,
            },
            {"description": "Ardesia plate", "quantity": 60, "unit_price": 11.25},
            {"description": "Tasting", "quantity": 1, "unit_price": 80, "tax_percent": 10},
        ],
        "discount_percent": 5,
        "shipping": 24,
        "tax_percent": 22,
        "tax_name": "VAT",
        "notes": "Valid for 30 days",
    },
    "customer": {
        "name": "Le Querce Restaurant",
        "subtitle": "Customer since 2021",
        "fields": [
            {"label": "Contact", "value": "Elena Prati"},
            {"label": "Payment", "value": "30 days"},
        ],
        "last_order": "OR-2048",
        "status": {"label": "In preparation", "tone": "progress"},
        "actions": [
            {"label": "Write", "url": "mailto:orders@app.example"},
            {"label": "Show the orders"},
        ],
    },
    "product": {
        "name": "Selce bowl",
        "detail": "Stoneware, 16 cm",
        "image": COL + "bowl.jpg",
        "price": 8.4,
        "currency": "EUR",
        "variants": {"label": "Glaze", "options": ["Fog", "Slate", "Moss"]},
        "quantity": {"value": 6, "max": 45},
        "submit": "Add to the order",
    },
    "order": {
        "number": "OR-2048",
        "subtitle": "28 December 2026",
        "status": {"label": "In preparation", "tone": "progress"},
        "summary": "3 items, 181 pieces",
        "total": 2002.26,
        "currency": "EUR",
        "images": [COL + "bowl.jpg", COL + "plate.jpg"],
        "actions": [{"label": "Open", "url": "/orders/2048"}],
    },
    "shipment": {
        "title": "OR-2046",
        "subtitle": "Courier 77120",
        "status": {"label": "On its way", "tone": "progress"},
        "steps": [
            {"label": "Prepared", "state": "done"},
            {"label": "Picked up", "state": "done", "note": "30 December, 17:10"},
            {"label": "Travelling", "state": "current"},
            {"label": "Delivered"},
        ],
        "arrival": "Friday 1 January, by 18:00",
    },
    "due_dates": {
        "title": "To collect",
        "currency": "EUR",
        "items": [
            {"date": "2027-01-20", "title": "Invoice 91", "detail": "Tre Archi", "amount": 128.4},
            {
                "date": "2026-12-15",
                "title": "Invoice 77",
                "detail": "Porto",
                "amount": 742,
                "action": "Remind them",
            },
            {"date": "2027-01-05", "title": "Invoice 88", "amount": 1210.1},
        ],
    },
    "person": {
        "name": "Elena Prati",
        "role": "Orders",
        "status": {"label": "On holiday", "tone": "attention"},
        "until": "Back on 7 January",
        "fields": [{"label": "Languages", "value": "Italian, English"}],
        "actions": [{"label": "Call", "url": "tel:+390000000000"}],
    },
    "org_chart": {
        "title": "Production",
        "top": {
            "name": "Marta Riva",
            "role": "Director",
            "team": [
                {"name": "Paolo Neri", "role": "Kilns", "team": [{"name": "Ada Conti"}]},
                {"name": "Elena Prati", "role": "Orders"},
            ],
        },
    },
    "document_preview": {
        "name": "Supply agreement.pdf",
        "info": "PDF, 2 pages",
        "url": "/files/agreement.pdf",
        "pages": [
            {"title": "Supply agreement", "text": "1. Object.\n\n2. Delivery."},
            {"text": "3. Price.\n\n4. Payment."},
        ],
    },
    "checklist": {
        "title": "Before the fair",
        "items": [
            {"label": "Book the stand", "detail": "Marta", "done": True},
            {"label": "Print the catalogue", "detail": "Elena"},
            {"label": "Pack the samples"},
        ],
        "submit": "Save the list",
    },
    "file_upload": {"label": "Photos of the damage", "hint": "Up to 5 pictures"},
}  # fmt: skip
