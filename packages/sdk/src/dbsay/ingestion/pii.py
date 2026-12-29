"""Find columns that probably hold personal data (LLD 8.3). Local rules, no model.

A flagged column never has its values sampled, stored or sent, so the rules lean towards flagging.
"""

import re
from collections.abc import Sequence
from ipaddress import ip_address

# Matched against whole words of the column name: `pan` must not match `company`.
PERSONAL_WORDS = {
    "email", "mail", "phone", "telephone", "mobile", "fax", "ssn", "aadhaar", "pan", "passport",
    "dob", "birth", "birthday", "birthdate", "address", "address2", "street", "zip", "postcode",
    "ip", "surname", "username", "login", "salary", "card", "iban", "password", "passwd", "token",
    "secret", "manager",
}  # fmt: skip
PERSONAL_PHRASES = (
    "first_name", "last_name", "full_name", "middle_name", "user_name", "postal_code",
    "account_number", "tax_id", "national_id",
)  # fmt: skip
# `address_id` is a key, not an address. These words are personal even as a number called _id.
NATIONAL_IDS = {"ssn", "aadhaar", "pan", "passport", "tax", "national"}
# A bare `name` is personal in a table about people and harmless in one about categories.
PEOPLE = {
    "customer", "client", "user", "staff", "employee", "person", "people", "patient", "member",
    "contact", "candidate", "dependent", "lead", "agent", "rep", "student", "driver", "guest",
}  # fmt: skip
FREE_TEXT_WORDS = {
    "note", "notes", "comment", "comments", "description", "message", "body", "payload", "data",
    "metadata", "remarks", "feedback", "text", "bio",
}  # fmt: skip

SAMPLE_SIZE = 200
MATCH_SHARE = 0.2

EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
PHONE = re.compile(r"\+?[\d\s().-]{9,20}")
DATE_LIKE = re.compile(r"\d{4}-\d{2}-\d{2}.*")
INTEGER_TYPE = re.compile(r"(?:tiny|small|medium|big)?int|serial|integer|long", re.IGNORECASE)
VARCHAR_LENGTH = re.compile(r"(?:character varying|varchar)\((\d+)\)", re.IGNORECASE)


def words(name: str) -> list[str]:
    """Split a column or table name: `homeAddress_2` gives home, address, 2."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name)
    return [word.lower() for word in re.split(r"[^A-Za-z0-9]+", spaced) if word]


def has_personal_name(table: str, column: str, data_type: str) -> bool:
    """On MongoDB a field is personal if the sub-document it is in is: `address.city`."""
    parent, _, field = column.rpartition(".")
    if parent:
        return has_personal_name(table, parent, "object") or _is_personal(parent, field, data_type)
    return _is_personal(table, column, data_type)


def _is_personal(table: str, column: str, data_type: str) -> bool:
    parts = words(column)
    if parts[-1:] == ["id"] and INTEGER_TYPE.match(data_type):
        return not NATIONAL_IDS.isdisjoint(parts)
    if not PERSONAL_WORDS.isdisjoint(parts):
        return True
    joined = "_".join(parts)
    if any(f"_{phrase}_" in f"_{joined}_" for phrase in PERSONAL_PHRASES):
        return True
    singular = {word.removesuffix("s") for word in words(table)}
    return joined == "name" and not singular.isdisjoint(PEOPLE)


def is_free_text(column: str, data_type: str) -> bool:
    """True for long text that could contain anything, and for JSON."""
    kind = data_type.lower()
    if kind.startswith("json"):
        return True
    length = VARCHAR_LENGTH.match(kind)
    long_text = kind in {"text", "mediumtext", "longtext", "character varying", "string"} or (
        length is not None and int(length[1]) > 255
    )
    return long_text and not FREE_TEXT_WORDS.isdisjoint(words(column))


def has_personal_values(values: Sequence[str]) -> bool:
    """True when a fifth or more of the values look like emails, phones, cards or IP addresses."""
    if not values:
        return False
    hits = sum(_looks_personal(value.strip()) for value in values)
    return hits / len(values) >= MATCH_SHARE


def _looks_personal(value: str) -> bool:
    return bool(EMAIL.fullmatch(value)) or _is_phone(value) or _is_card(value) or _is_ip(value)


def _is_phone(value: str) -> bool:
    if not PHONE.fullmatch(value) or DATE_LIKE.fullmatch(value):
        return False
    digits = sum(character.isdigit() for character in value)
    return 9 <= digits <= 15


def _is_card(value: str) -> bool:
    digits = value.replace(" ", "").replace("-", "")
    if not (digits.isascii() and digits.isdigit() and 13 <= len(digits) <= 19):
        return False
    total = 0
    for position, character in enumerate(reversed(digits)):
        digit = int(character) * (1 + position % 2)
        total += digit - 9 if digit > 9 else digit
    return total % 10 == 0


def _is_ip(value: str) -> bool:
    try:
        ip_address(value)
    except ValueError:
        return False
    return not value.isdigit()
