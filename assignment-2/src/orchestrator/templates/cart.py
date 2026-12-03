"""Cart operations for a single reader session."""

from .models import CartLine


def set_quantity(cart: dict, books: dict, book_id: str, quantity: int) -> None:
    line = CartLine(book_id, quantity)
    book = books.get(book_id)
    if book is None or book["stock"] <= 0:
        raise ValueError("该图书目前不可售")
    cart[line.book_id] = line.quantity


def remove(cart: dict, book_id: str) -> None:
    cart.pop(book_id, None)

