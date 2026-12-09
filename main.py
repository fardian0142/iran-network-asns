
import json
import logging
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests


BASE_DIR = Path(__file__).resolve().parent
OUTPUT_JSON = BASE_DIR / "asn_database.json"
OUTPUT_TXT = BASE_DIR / "iran_asn.txt"

COUNTRY = "IR"

COUNTRY_ASNS_URL = (
    "https://stat.ripe.net/data/country-asns/data.json"
)

COUNTRY_RESOURCE_URL = (
    "https://stat.ripe.net/data/country-resource-list/data.json"
)

REQUEST_TIMEOUT = 30
MAX_RETRIES = 3
RETRY_DELAY = 3

HEADERS = {
    "User-Agent": "iran-network-asns/1.0",
    "Accept": "application/json",
}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

logger = logging.getLogger("iran-network-asns")


def fetch_json(url, params):
    last_error = None

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            response = requests.get(
                url,
                params=params,
                headers=HEADERS,
                timeout=REQUEST_TIMEOUT,
            )

            response.raise_for_status()
            payload = response.json()

            if not isinstance(payload, dict):
                raise ValueError("Invalid API response format")

            if payload.get("status") not in (None, "ok"):
                raise ValueError(
                    f"API returned status: {payload.get('status')}"
                )

            return payload

        except (
            requests.RequestException,
            ValueError,
            json.JSONDecodeError,
        ) as error:
            last_error = error
            logger.warning(
                "Request attempt %s/%s failed: %s",
                attempt,
                MAX_RETRIES,
                error,
            )

            if attempt < MAX_RETRIES:
                time.sleep(RETRY_DELAY * attempt)

    raise RuntimeError(
        f"Unable to retrieve API data: {last_error}"
    )


def parse_asn_values(value):
    results = set()

    if isinstance(value, bool):
        return results

    if isinstance(value, int):
        if 0 < value <= 4294967295:
            results.add(value)
        return results

    if isinstance(value, str):
        patterns = (
            r"AsnSingle\(\s*(\d+)\s*\)",
            r"\bAS\s*(\d+)\b",
        )

        for pattern in patterns:
            for match in re.findall(
                pattern,
                value,
                flags=re.IGNORECASE,
            ):
                number = int(match)

                if 0 < number <= 4294967295:
                    results.add(number)

        return results

    if isinstance(value, (list, tuple, set)):
        for item in value:
            results.update(parse_asn_values(item))

        return results

    if isinstance(value, dict):
        for key in ("asn", "asns", "value"):
            if key in value:
                results.update(
                    parse_asn_values(value[key])
                )

    return results


def get_country_asns_data(payload):
    data = payload.get("data", {})

    if not isinstance(data, dict):
        raise ValueError("Country ASNs response has no valid data")

    countries = data.get("countries", [])

    if not isinstance(countries, list):
        raise ValueError("Invalid countries field")

    country_data = next(
        (
            item
            for item in countries
            if isinstance(item, dict)
            and item.get("resource") == COUNTRY
        ),
        None,
    )

    if country_data is None:
        raise ValueError("Iran data was not found in Country ASNs")

    routed = parse_asn_values(
        country_data.get("routed", "")
    )

    non_routed = parse_asn_values(
        country_data.get("non_routed", "")
    )

    registered = routed | non_routed

    stats = country_data.get("stats", {})

    return {
        "registered": registered,
        "routed": routed,
        "non_routed": non_routed,
        "stats": stats if isinstance(stats, dict) else {},
        "latest_time": data.get("latest_time"),
        "query_time": data.get("query_time"),
    }


def get_country_resource_asns(payload):
    data = payload.get("data", {})

    if not isinstance(data, dict):
        raise ValueError("Country Resource List has no valid data")

    resources = data.get("resources", {})

    if not isinstance(resources, dict):
        raise ValueError("Invalid resources field")

    return parse_asn_values(
        resources.get("asn", [])
    )


def fetch_primary_source():
    logger.info("Fetching Iranian ASNs from Country ASNs API")

    payload = fetch_json(
        COUNTRY_ASNS_URL,
        {
            "resource": COUNTRY,
            "lod": 1,
        },
    )

    return get_country_asns_data(payload)


def fetch_secondary_source():
    logger.info("Fetching Iranian ASNs from Country Resource List API")

    payload = fetch_json(
        COUNTRY_RESOURCE_URL,
        {
            "resource": COUNTRY,
        },
    )

    return get_country_resource_asns(payload)


def build_database(primary, secondary):
    routed = primary["routed"]
    non_routed = primary["non_routed"]
    registered = primary["registered"] | secondary

    all_asns = sorted(registered)

    records = []

    for asn in all_asns:
        sources = []

        if asn in primary["registered"]:
            sources.append("country-asns")

        if asn in secondary:
            sources.append("country-resource-list")

        records.append({
            "asn": asn,
            "name": f"AS{asn}",
            "country": COUNTRY,
            "registered": True,
            "routed": asn in routed,
            "sources": sources,
        })

    return {
        "country": COUNTRY,
        "country_name": "Iran",
        "generated_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "source_data_time": primary.get("latest_time"),
        "query_time": primary.get("query_time"),
        "sources": {
            "primary": COUNTRY_ASNS_URL,
            "secondary": COUNTRY_RESOURCE_URL,
        },
        "statistics": {
            "total_registered": len(all_asns),
            "routed": len(routed),
            "non_routed": len(non_routed),
            "secondary_only": len(
                secondary - primary["registered"]
            ),
            "api_registered_count": primary["stats"].get(
                "registered"
            ),
            "api_routed_count": primary["stats"].get(
                "routed"
            ),
        },
        "asns": records,
    }


def save_database(database):
    OUTPUT_JSON.write_text(
        json.dumps(
            database,
            ensure_ascii=False,
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )

    asn_lines = [
        f"AS{item['asn']}"
        for item in database["asns"]
    ]

    OUTPUT_TXT.write_text(
        "\n".join(asn_lines) + (
            "\n" if asn_lines else ""
        ),
        encoding="utf-8",
    )

    logger.info("Saved %s", OUTPUT_JSON.name)
    logger.info("Saved %s", OUTPUT_TXT.name)


def main():
    try:
        primary = fetch_primary_source()
        secondary = fetch_secondary_source()

        database = build_database(
            primary,
            secondary,
        )

        if not database["asns"]:
            raise RuntimeError(
                "No Iranian ASNs were returned"
            )

        save_database(database)

        stats = database["statistics"]

        logger.info("Iran ASN discovery completed")
        logger.info(
            "Total registered: %s",
            stats["total_registered"],
        )
        logger.info(
            "Routed: %s",
            stats["routed"],
        )
        logger.info(
            "Non-routed: %s",
            stats["non_routed"],
        )
        logger.info(
            "Secondary only: %s",
            stats["secondary_only"],
        )

    except Exception as error:
        logger.exception("Discovery failed: %s", error)
        sys.exit(1)


if __name__ == "__main__":
    main()
