"""Maintain book and order records in the local bookstore."""

from dataclasses import asdict

from .models import Book
from .storage import load, save


def update_book(path, book: Book) -> None:
    snapshot = load(path)
    snapshot["books"][book.id] = asdict(book)
    save(path, snapshot)


def pending_orders(path) -> list[dict]:
    return [order for order in load(path)["orders"].values()
            if order["status"] == "pending"]


def process_order(path, order_id: str) -> None:
    snapshot = load(path)
    order = snapshot["orders"].get(order_id)
    if order is None:
        raise ValueError("订单不存在")
    if order["status"] != "pending":
        raise ValueError("订单已处理")
    order["status"] = "processed"
    save(path, snapshot)
