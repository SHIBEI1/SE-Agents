"""Submit a complete order to the single-user local store."""

from dataclasses import asdict
from uuid import uuid4

from .models import Order, OrderLine
from .storage import load, save


def submit(path, cart: dict) -> Order:
    snapshot = load(path)
    books = snapshot["books"]
    lines = []
    for book_id, quantity in cart.items():
        book = books.get(book_id)
        if book is None:
            raise ValueError(f"图书不存在：{book_id}")
        line = OrderLine(book_id, quantity, book["price_cents"])
        if book["stock"] < quantity:
            raise ValueError(f"库存不足：{book_id}，剩余 {book['stock']} 本")
        lines.append(line)

    order = Order(uuid4().hex, tuple(lines))
    for line in order.lines:
        books[line.book_id]["stock"] -= line.quantity
    snapshot["orders"][order.id] = asdict(order)
    save(path, snapshot)
    cart.clear()
    return order

