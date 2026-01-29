import time
from typing import Any, Dict, List

import requests
import pandas as pd

BASE_URL = "https://gamma-api.polymarket.com/events"


def fetch_all_crypto_events(
    tag_slug: str = "crypto-prices",
    max_limit: int = 100,
    max_pages: int = 3,
) -> List[Dict[str, Any]]:
    """
    Haalt Polymarket events op met een bepaalde tag (bv. 'crypto-prices'),
    met paginatie via limit/offset.
    """
    all_events: List[Dict[str, Any]] = []
    offset = 0
    page_count = 0

    while True:
        params = {
            "tag_slug": tag_slug,
            "limit": max_limit,
            "offset": offset,
            "order": "id",
            "ascending": False,
        }

        r = requests.get(BASE_URL, params=params, timeout=20)
        r.raise_for_status()
        events = r.json()

        # API hoort een lijst terug te geven
        if not isinstance(events, list) or not events:
            break

        all_events.extend(events)

        # naar volgende page
        offset += max_limit
        page_count += 1

        # als laatste page (minder dan limit rows)
        if len(events) < max_limit:
            break

        # veiligheids-cap
        if max_pages and page_count >= max_pages:
            break

        # kleine delay om API niet te spammen
        time.sleep(0.2)

    return all_events


def extract_event_market_data(events: List[Dict[str, Any]]) -> pd.DataFrame:
    """
    Zet events + markets om naar een platte tabel:
    1 rij per market, met event_id, event_slug, market_id, market_slug, condition_id, datums, closed.
    """
    flattened_rows: List[Dict[str, Any]] = []

    for event in events:
        event_id = event.get("id")
        event_slug = event.get("slug")
        start_date = event.get("startDate")
        end_date = event.get("endDate")

        markets = event.get("markets") or []
        for market in markets:
            flattened_rows.append(
                {
                    "event_id": event_id,
                    "event_slug": event_slug,
                    "market_id": market.get("id"),
                    "market_slug": market.get("slug"),
                    "condition_id": market.get("conditionId"),
                    "closed": market.get("closed"),
                    "start_date": start_date,
                    "end_date": end_date,
                }
            )

    if not flattened_rows:
        return pd.DataFrame()

    df = pd.DataFrame(flattened_rows)
    return df


def get_crypto_markets(
    tag_slug: str = "crypto-prices",
    max_pages: int = 3,
) -> pd.DataFrame:
    """
    Hoge-niveau functie voor je Streamlit UI:

    - Haalt events op met de gegeven tag
    - Flattent ze naar een DataFrame met 1 rij per market

    Return:
        pandas.DataFrame met kolommen:
        event_id, event_slug, market_id, market_slug, condition_id, closed, start_date, end_date
    """
    events = fetch_all_crypto_events(
        tag_slug=tag_slug,
        max_limit=100,
        max_pages=max_pages,
    )

    if not events:
        return pd.DataFrame()

    df = extract_event_market_data(events)
    return df
