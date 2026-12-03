"""Bookstore data model for the first implementation task."""

from dataclasses import dataclass, field


def positive(value: int) -> bool:
    return type(value) is int and value > 0


@dataclass(frozen=True)
class Book:
    id: str
    title: str
    author: str
    price_cents: int
    stock: int
    description: str = ""

    def __post_init__(self):
        if not all(isinstance(value, str) and value.strip()
                   for value in (self.id, self.title, self.author)):
            raise ValueError("Book ID, title and author are required")
        if not positive(self.price_cents) or type(self.stock) is not int or self.stock < 0:
            raise ValueError("Invalid price or stock")


@dataclass(frozen=True)
class CartLine:
    book_id: str
    quantity: int

    def __post_init__(self):
        if not self.book_id or not positive(self.quantity):
            raise ValueError("Invalid cart line")


@dataclass(frozen=True)
class OrderLine(CartLine):
    price_cents: int

    def __post_init__(self):
        super().__post_init__()
        if not positive(self.price_cents):
            raise ValueError("Invalid order price")


@dataclass(frozen=True)
class Order:
    id: str
    lines: tuple[OrderLine, ...]
    status: str = "pending"

    def __post_init__(self):
        if not self.id or not self.lines or self.status not in {"pending", "processed"}:
            raise ValueError("Invalid order")

    @property
    def total_cents(self):
        return sum(line.price_cents * line.quantity for line in self.lines)

