"""Catalog queries over a bookstore snapshot."""


def search(books: dict, keyword: str = "") -> list:
    query = keyword.strip().casefold()
    return [book for book in books.values()
            if query in book["title"].casefold() or query in book["author"].casefold()]


def detail(books: dict, book_id: str) -> dict:
    if book_id not in books:
        raise ValueError("图书不存在")
    return books[book_id].copy()

