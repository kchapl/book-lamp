import csv
import html
import io
import re
from typing import Any, Dict, List, Optional

from book_lamp.utils.authors import parse
from book_lamp.utils.books import normalize_isbn, split_title_parts
from book_lamp.utils.readings import ENDING_STATUSES, IN_PROGRESS_STATUS, RATED_STATUS


def normalize_date(date_str: str) -> str:
    """Convert common date formats to YYYY-MM-DD."""
    if not date_str:
        return ""

    # Already YYYY-MM-DD
    if re.match(r"^\d{4}-\d{2}-\d{2}$", date_str):
        return date_str

    # Handle MM/DD/YYYY
    match = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", date_str)
    if match:
        m, d, y = match.groups()
        return f"{y}-{int(m):02d}-{int(d):02d}"

    # Handle MM/DD/YY (assume 20xx for now as Libib is modern)
    match = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{2})$", date_str)
    if match:
        m, d, y = match.groups()
        return f"20{y}-{int(m):02d}-{int(d):02d}"

    return date_str


def parse_libib_csv(csv_content: str) -> List[Dict[str, Any]]:
    """Parse Libib CSV content into a list of book and reading data.

    Expected columns:
    Title, Author, ISBN, UPC, LCCN, Item Type, Publish Date, Publisher,
    Rating, Review, Tags, Notes, Date Added, Date Completed, Price
    """
    stream = io.StringIO(csv_content)
    # Some Libib exports might have a BOM
    if csv_content.startswith("\ufeff"):
        stream.seek(1)

    reader = csv.DictReader(stream)
    results = []

    for row in reader:
        # Map headers (case-insensitive and handling potential spaces)
        def get_val(keys: List[str]) -> str:
            for k in row.keys():
                if k is None:
                    continue
                clean_k = k.strip().lower().replace("_", " ").replace("-", " ")
                if clean_k in [key.lower().replace("_", " ").replace("-", " ") for key in keys]:
                    val = row[k]
                    if val is None:
                        return ""
                    return html.unescape(str(val).strip())
            return ""

        title = get_val(["Title", "Item Title"])
        author = get_val(["Author", "Creators", "Author(s)", "Item Author"])
        isbn_val = get_val(["ISBN", "ISBN 13", "ISBN 10", "ean_isbn13", "upc_isbn10", "ean", "upc"])
        isbn = normalize_isbn(isbn_val)
        publish_date = get_val(["Publish Date"])
        rating_str = get_val(["Rating"])
        date_added = normalize_date(get_val(["Date Added", "added"]))
        date_completed = normalize_date(get_val(["Date Completed", "completed"]))
        date_began = normalize_date(get_val(["began"]))
        libib_status = get_val(["Reading Status", "Status"])
        publisher = get_val(["Publisher", "Published By"])
        description = get_val(["Description", "Notes", "Item Description"])
        series = get_val(["Series"])
        dewey_decimal = get_val(["DDC", "Dewey", "Classification"])
        language = get_val(["Language"])
        page_count_str = get_val(["Page Count", "Pages"])
        # Item Type is Libib's media type ("book"), not a binding, so it is not a
        # fallback for the physical format; without the column the field is empty.
        physical_format = get_val(["Physical Format"])
        edition = get_val(["Edition"])

        thumbnail_url = get_val(["Thumbnail", "Image", "Image URL", "Cover", "Cover URL"])
        cover_url = get_val(["Large Image", "High Res Cover"])

        page_count = None
        if page_count_str:
            try:
                # Handle floats and weird chars
                page_count = int(float(re.sub(r"[^\d.]", "", page_count_str)))
            except (ValueError, TypeError):
                page_count = None

        if not title.strip() or not isbn.strip():
            continue

        # An imported title is text from a file and may carry its subtitle in
        # the same cell, so it is split where it is read.
        title, subtitle = split_title_parts(title)

        # Basic year extraction from publish_date
        year = None
        if publish_date:
            year_match = re.search(r"\d{4}", publish_date)
            if year_match:
                year = int(year_match.group())

        # Rating conversion
        rating = 0
        if rating_str:
            try:
                rating = int(float(rating_str))
            except (ValueError, TypeError):
                rating = 0

        # Reading Logic
        # If we have a completed date, it's definitely Completed.
        # If we only have an added date, we'll assume it's Completed on that day for the sake of history,
        # unless it's very recent? Actually, let's just use what's there.
        # Status mapping
        # Libib: Abandoned, Not begun, In progress, Completed
        # Book Lamp: Abandoned, In Progress, Completed
        status: Optional[str] = "Completed"
        if libib_status:
            ls = libib_status.lower()
            if "abandon" in ls:
                status = "Abandoned"
            elif "progress" in ls:
                status = "In Progress"
            elif "begun" in ls or "not" in ls:
                status = "Not begun"  # We'll allow this or map to In Progress?
                # Let's stick to Book Lamp's 3 states. If not begun, we might just not add a record?
                # Actually let's just use "In Progress" or skip.
                # User said "Each entry will create a new reading history record".
                # If "Not begun", it's just on the shelf. Maybe we skip the record but add the book.
                pass
            else:
                status = "Completed"
        elif date_completed:
            status = "Completed"
        elif date_added:
            status = "In Progress"

        if libib_status and "not begun" in libib_status.lower():
            # If not begun, don't create a reading, just the book.
            status = None

        # Prefer 'began' date, then 'added' date, then 'completed' date
        start_date = date_began if date_began else (date_added if date_added else date_completed)
        end_date = date_completed if date_completed else None  # Don't fill end_date if not completed

        # Sanity check: Start date shouldn't be after end date
        if start_date and end_date and start_date > end_date:
            # If they conflict, assume the record was completed on the end_date
            # and we just don't have a reliable start date.
            start_date = end_date

        # If no dates at all, use today
        if not start_date and status:
            from datetime import date

            start_date = date.today().isoformat()

        # An In Progress row with a completion date in the file is still open; a
        # stale completion date would make the row unwritable and roll back the
        # whole import (see book_lamp.utils.readings).
        if status == IN_PROGRESS_STATUS:
            end_date = None

        # A Reading that has ended always says when it ended, so nothing above
        # may leave an ending status open (see book_lamp.utils.readings).
        if status in ENDING_STATUSES and not end_date:
            end_date = start_date

        # A rating is a verdict on a finished Reading, so a cell on a row that
        # did not reach Completed has nothing to attach to and is not imported
        # (see book_lamp.utils.readings).
        if status != RATED_STATUS:
            rating = 0

        results.append(
            {
                "book": {
                    "isbn13": isbn,
                    "title": title,
                    "subtitle": subtitle,
                    # A CSV cell is text that lists names, so it is read once
                    # here, at the file edge.
                    "authors": parse(author),
                    "author": author,
                    "publication_year": year,
                    "publisher": publisher,
                    "description": description,
                    "series": series,
                    "bisac_category": dewey_decimal,
                    "language": language,
                    "page_count": page_count,
                    "physical_format": physical_format,
                    "edition": edition,
                    "thumbnail_url": thumbnail_url,
                    "cover_url": cover_url,
                },
                "record": (
                    {
                        "status": status,
                        "start_date": start_date,
                        "end_date": end_date,
                        "rating": rating,
                    }
                    if status
                    else None
                ),
            }
        )

    return results
