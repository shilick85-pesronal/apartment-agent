from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Listing:
    source: str                      # "yad2"
    id: str                          # unique within source
    url: str
    price: Optional[int] = None
    rooms: Optional[float] = None
    floor: Optional[int] = None
    sqm: Optional[int] = None
    city: str = ""
    neighborhood: str = ""
    street: str = ""
    property_type: str = ""
    description: str = ""
    images: list = field(default_factory=list)
    elevator: Optional[bool] = None
    mamad: Optional[bool] = None
    balcony: Optional[bool] = None
    parking: Optional[bool] = None
    entrance_date: str = ""
    is_agency: bool = False
    contact_name: str = ""
    phone: str = ""                  # only when found in the listing text
    extras: list = field(default_factory=list)   # e.g. ["⭐ פרקט", "⭐ מרפסת"]
    score: int = 0

    @property
    def key(self) -> str:
        return f"{self.source}:{self.id}"

    @property
    def address(self) -> str:
        parts = [p for p in (self.street, self.neighborhood, self.city) if p]
        return ", ".join(parts)
