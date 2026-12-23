import io

from app.db import DataSession, sanitize_identifier


def test_sanitize_identifier():
    assert sanitize_identifier("Order Date (IST)") == "order_date_ist"
    assert sanitize_identifier("Total ₹") == "total"
    assert sanitize_identifier("2026 Sales") == "t_2026_sales"
    assert sanitize_identifier("   ") == "col"


def test_duplicate_columns_and_multi_table_join():
    db = DataSession()
    customers = io.StringIO("ID,ID,Name\n1,A,Aarav\n2,B,Diya\n")
    orders = io.StringIO("Order ID,Customer ID,Amount\n101,1,500\n102,2,1200\n")

    t1 = db.load_file(customers, "customers.csv")
    t2 = db.load_file(orders, "orders.csv")

    assert t1 == ["customers"]
    assert t2 == ["orders"]

    # Duplicate column 'ID' should become 'id' and 'id_2'
    cols = [c[0] for c in db.conn.execute('DESCRIBE "customers"').fetchall()]
    assert cols == ["id", "id_1", "name"]

    # Verify JOIN works
    res = db.conn.execute(
        "SELECT c.name, o.amount FROM customers c JOIN orders o ON c.id = o.customer_id ORDER BY o.amount"
    ).fetchall()
    assert res == [("Aarav", 500), ("Diya", 1200)]

    schema = db.get_schema_summary()
    assert "Table: customers (2 rows)" in schema
    assert "Table: orders (2 rows)" in schema
    db.close()