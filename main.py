
import ipaddress
import json
import logging
import random
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

import requests


BASE_DIR = Path(__file__).resolve().parent

OUTPUT_ASN_JSON = BASE_DIR / "asn_database.json"
OUTPUT_ASN_TXT = BASE_DIR / "iran_asn.txt"

OUTPUT_CIDR_JSON = BASE_DIR / "cidr_database.json"
OUTPUT_CIDR_TXT = BASE_DIR / "iran_cidrs.txt"
OUTPUT_IPV4_TXT = BASE_DIR / "iran_ipv4_cidrs.txt"
OUTPUT_IPV6_TXT = BASE_DIR / "iran_ipv6_cidrs.txt"

COUNTRY = "IR"
COUNTRY_NAME = "Iran"

COUNTRY_ASNS_URL = (
    "https://stat.ripe.net/data/country-asns/data.json"
)

COUNTRY_RESOURCE_URL = (
    "https://stat.ripe.net/data/country-resource-list/data.json"
)

RIS_PREFIXES_URL = (
    "https://stat.ripe.net/data/ris-prefixes/data.json"
)

SOURCE_APP = "iran-network-asns"

REQUEST_TIMEOUT = 45
MAX_RETRIES = 3
RETRY_DELAY = 3
MAX_WORKERS = 5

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

            if payload.get("status") != "ok":
                raise ValueError(
                    f"API returned status: {payload.get('status')}"
                )

            return payload

        except (
            requests.RequestException,
            ValueError,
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
            matches = re.findall(
                pattern,
                value,
                flags=re.IGNORECASE,
            )

            for match in matches:
                number = int(match)

                if 0 < number <= 4294967295:
                    results.add(number)

        return results

    if isinstance(value, (list, tuple, set)):
        for item in value:
            results.update(
                parse_asn_values(item)
            )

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
        raise ValueError(
            "Country ASNs response has no valid data"
        )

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
        raise ValueError(
            "Iran data was not found in Country ASNs"
        )

    routed = parse_asn_values(
        country_data.get("routed", "")
    )

    non_routed = parse_asn_values(
        country_data.get("non_routed", "")
    )

    registered = routed | non_routed

    stats = country_data.get("stats", {})

    if not registered:
        raise ValueError(
            "No Iranian ASNs found in primary source"
        )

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
        raise ValueError(
            "Country Resource List has no valid data"
        )

    resources = data.get("resources", {})

    if not isinstance(resources, dict):
        raise ValueError("Invalid resources field")

    return parse_asn_values(
        resources.get("asn", [])
    )


def fetch_primary_source():
    logger.info(
        "Fetching Iranian ASNs from Country ASNs API"
    )

    payload = fetch_json(
        COUNTRY_ASNS_URL,
        {
            "resource": COUNTRY,
            "lod": 1,
            "sourceapp": SOURCE_APP,
        },
    )

    return get_country_asns_data(payload)


def fetch_secondary_source():
    logger.info(
        "Fetching Iranian ASNs from Country Resource List API"
    )

    payload = fetch_json(
        COUNTRY_RESOURCE_URL,
        {
            "resource": COUNTRY,
            "sourceapp": SOURCE_APP,
        },
    )

    return get_country_resource_asns(payload)


def build_asn_database(primary, secondary):
    routed = primary["routed"]
    non_routed = primary["non_routed"]

    registered = (
        primary["registered"] | secondary
    )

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
        "country_name": COUNTRY_NAME,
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


def normalize_prefixes(values, version):
    if not isinstance(values, list):
        raise ValueError(
            f"Invalid IPv{version} prefix list"
        )

    result = set()

    for value in values:
        if not isinstance(value, str):
            continue

        try:
            network = ipaddress.ip_network(
                value,
                strict=False,
            )

            if network.version != version:
                continue

            if (
                network.is_unspecified
                or network.is_loopback
                or network.is_link_local
                or network.is_multicast
            ):
                continue

            if network.prefixlen == 0:
                continue

            result.add(str(network))

        except ValueError:
            logger.warning(
                "Invalid IPv%s prefix ignored: %s",
                version,
                value,
            )

    return sorted(
        result,
        key=lambda item: (
            int(
                ipaddress.ip_network(item).network_address
            ),
            ipaddress.ip_network(item).prefixlen,
        ),
    )


def fetch_asn_prefixes(asn):
    payload = fetch_json(
        RIS_PREFIXES_URL,
        {
            "resource": f"AS{asn}",
            "list_prefixes": "true",
            "types": "o",
            "af": "v4,v6",
            "noise": "filter",
            "sourceapp": SOURCE_APP,
        },
    )

    data = payload.get("data", {})

    if not isinstance(data, dict):
        raise ValueError(
            f"AS{asn}: invalid RIS Prefixes response"
        )

    resource = str(data.get("resource", "")).upper()

    if resource not in (
        str(asn),
        f"AS{asn}",
    ):
        raise ValueError(
            f"AS{asn}: unexpected API resource {resource}"
        )

    prefixes = data.get("prefixes")

    if not isinstance(prefixes, dict):
        raise ValueError(
            f"AS{asn}: missing prefixes data"
        )

    ipv4_data = prefixes.get("v4", {})
    ipv6_data = prefixes.get("v6", {})

    if not isinstance(ipv4_data, dict):
        raise ValueError(
            f"AS{asn}: invalid IPv4 data"
        )

    if not isinstance(ipv6_data, dict):
        raise ValueError(
            f"AS{asn}: invalid IPv6 data"
        )

    ipv4 = normalize_prefixes(
        ipv4_data.get("originating", []),
        4,
    )

    ipv6 = normalize_prefixes(
        ipv6_data.get("originating", []),
        6,
    )

    return {
        "asn": asn,
        "name": f"AS{asn}",
        "country": COUNTRY,
        "ipv4": ipv4,
        "ipv6": ipv6,
        "ipv4_count": len(ipv4),
        "ipv6_count": len(ipv6),
        "total_prefixes": len(ipv4) + len(ipv6),
        "query_time": data.get("query_time"),
        "latest_time": data.get("latest_time"),
    }


def collect_asn_prefixes(asns):
    results = []
    failures = []

    logger.info(
        "Starting CIDR discovery for %s routed ASNs",
        len(asns),
    )

    with ThreadPoolExecutor(
        max_workers=MAX_WORKERS
    ) as executor:

        futures = {
            executor.submit(
                fetch_asn_prefixes,
                asn,
            ): asn
            for asn in asns
        }

        completed = 0

        for future in as_completed(futures):
            asn = futures[future]
            completed += 1

            try:
                result = future.result()
                results.append(result)

                logger.info(
                    "[%s/%s] AS%s | IPv4: %s | IPv6: %s",
                    completed,
                    len(asns),
                    asn,
                    result["ipv4_count"],
                    result["ipv6_count"],
                )

            except Exception as error:
                failures.append({
                    "asn": asn,
                    "error": str(error),
                })

                logger.error(
                    "[%s/%s] AS%s failed: %s",
                    completed,
                    len(asns),
                    asn,
                    error,
                )

    if failures:
        failed_asns = ", ".join(
            f"AS{item['asn']}"
            for item in failures
        )

        raise RuntimeError(
            f"CIDR discovery incomplete. "
            f"{len(failures)} ASN requests failed: "
            f"{failed_asns}"
        )

    return sorted(
        results,
        key=lambda item: item["asn"],
    )


def build_cidr_database(asn_results):
    prefix_origins = {}

    for result in asn_results:
        asn = result["asn"]

        for prefix in result["ipv4"] + result["ipv6"]:
            prefix_origins.setdefault(
                prefix,
                set(),
            ).add(asn)

    all_prefixes = sorted(
        prefix_origins,
        key=lambda item: (
            ipaddress.ip_network(item).version,
            int(
                ipaddress.ip_network(item).network_address
            ),
            ipaddress.ip_network(item).prefixlen,
        ),
    )

    prefix_records = []

    for prefix in all_prefixes:
        network = ipaddress.ip_network(prefix)

        prefix_records.append({
            "prefix": prefix,
            "version": network.version,
            "origin_asns": sorted(
                prefix_origins[prefix]
            ),
        })

    ipv4_count = sum(
        1
        for item in prefix_records
        if item["version"] == 4
    )

    ipv6_count = sum(
        1
        for item in prefix_records
        if item["version"] == 6
    )

    total_asn_prefixes = sum(
        item["total_prefixes"]
        for item in asn_results
    )

    return {
        "country": COUNTRY,
        "country_name": COUNTRY_NAME,
        "generated_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "source": RIS_PREFIXES_URL,
        "source_app": SOURCE_APP,
        "method": "RIPE RIS originated prefixes",
        "statistics": {
            "total_routed_asns": len(asn_results),
            "total_asn_prefixes": total_asn_prefixes,
            "unique_prefixes": len(prefix_records),
            "ipv4_prefixes": ipv4_count,
            "ipv6_prefixes": ipv6_count,
            "duplicate_origins": (
                total_asn_prefixes - len(prefix_records)
            ),
            "asns_with_prefixes": sum(
                1
                for item in asn_results
                if item["total_prefixes"] > 0
            ),
            "asns_without_prefixes": sum(
                1
                for item in asn_results
                if item["total_prefixes"] == 0
            ),
        },
        "query_times": sorted({
            item["query_time"]
            for item in asn_results
            if item["query_time"]
        }),
        "asns": asn_results,
        "prefixes": prefix_records,
    }


def load_previous_prefixes():
    if not OUTPUT_CIDR_JSON.exists():
        logger.info(
            "Previous CIDR database not found. "
            "All current prefixes will be treated as new."
        )
        return set()

    try:
        with OUTPUT_CIDR_JSON.open(
            "r",
            encoding="utf-8",
        ) as file:
            previous_data = json.load(file)

    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(
            f"Unable to read previous CIDR database: {error}"
        ) from error

    if not isinstance(previous_data, dict):
        raise ValueError(
            "Previous CIDR database has an invalid structure"
        )

    previous_records = previous_data.get("prefixes")

    if not isinstance(previous_records, list):
        raise ValueError(
            "Previous CIDR database has no valid prefixes list"
        )

    previous_prefixes = set()

    for item in previous_records:
        if not isinstance(item, dict):
            continue

        prefix = item.get("prefix")

        if not isinstance(prefix, str):
            continue

        try:
            network = ipaddress.ip_network(
                prefix,
                strict=False,
            )
            previous_prefixes.add(str(network))

        except ValueError:
            logger.warning(
                "Invalid previous CIDR ignored: %s",
                prefix,
            )

    logger.info(
        "Loaded %s previous unique CIDR prefixes",
        len(previous_prefixes),
    )

    return previous_prefixes


def shuffle_prefixes(prefixes, previous_prefixes):
    current_prefixes = set(prefixes)

    new_prefixes = list(
        current_prefixes - previous_prefixes
    )

    existing_prefixes = list(
        current_prefixes & previous_prefixes
    )

    random.SystemRandom().shuffle(new_prefixes)
    random.SystemRandom().shuffle(existing_prefixes)

    return new_prefixes + existing_prefixes


def apply_prefix_priority_and_shuffle(cidr_database):
    previous_prefixes = load_previous_prefixes()

    prefix_records = {
        item["prefix"]: item
        for item in cidr_database["prefixes"]
    }

    ordered_prefixes = shuffle_prefixes(
        prefix_records.keys(),
        previous_prefixes,
    )

    cidr_database["prefixes"] = [
        prefix_records[prefix]
        for prefix in ordered_prefixes
    ]

    new_prefixes = (
        set(ordered_prefixes) - previous_prefixes
    )

    new_ipv4_count = 0
    new_ipv6_count = 0

    for asn_result in cidr_database["asns"]:
        for version in ("ipv4", "ipv6"):
            ordered = shuffle_prefixes(
                asn_result[version],
                previous_prefixes,
            )

            asn_result[version] = ordered

            if version == "ipv4":
                new_ipv4_count += sum(
                    1 for prefix in ordered
                    if prefix in new_prefixes
                )
            else:
                new_ipv6_count += sum(
                    1 for prefix in ordered
                    if prefix in new_prefixes
                )

    logger.info(
        "New unique CIDR prefixes: %s",
        len(new_prefixes),
    )

    logger.info(
        "Existing unique CIDR prefixes: %s",
        len(ordered_prefixes) - len(new_prefixes),
    )

    logger.info(
        "New IPv4 ASN-prefix entries: %s",
        new_ipv4_count,
    )

    logger.info(
        "New IPv6 ASN-prefix entries: %s",
        new_ipv6_count,
    )

    return cidr_database


def write_atomic(path, content):
    temporary_path = path.with_name(
        f".{path.name}.tmp"
    )

    temporary_path.write_text(
        content,
        encoding="utf-8",
    )

    temporary_path.replace(path)


def save_outputs(asn_database, cidr_database):
    asn_json = json.dumps(
        asn_database,
        ensure_ascii=False,
        indent=2,
    ) + "\n"

    cidr_json = json.dumps(
        cidr_database,
        ensure_ascii=False,
        indent=2,
    ) + "\n"

    asn_lines = [
        f"AS{item['asn']}"
        for item in asn_database["asns"]
    ]

    ipv4 = [
        item["prefix"]
        for item in cidr_database["prefixes"]
        if item["version"] == 4
    ]

    ipv6 = [
        item["prefix"]
        for item in cidr_database["prefixes"]
        if item["version"] == 6
    ]

    all_cidrs = ipv4 + ipv6

    outputs = {
        OUTPUT_ASN_JSON: asn_json,
        OUTPUT_ASN_TXT: (
            "\n".join(asn_lines) + "\n"
        ),
        OUTPUT_CIDR_JSON: cidr_json,
        OUTPUT_CIDR_TXT: (
            "\n".join(all_cidrs) + "\n"
        ),
        OUTPUT_IPV4_TXT: (
            "\n".join(ipv4) + "\n"
        ),
        OUTPUT_IPV6_TXT: (
            "\n".join(ipv6) + "\n"
        ),
    }

    for path, content in outputs.items():
        write_atomic(path, content)
        logger.info("Saved %s", path.name)


def main():
    try:
        primary = fetch_primary_source()
        secondary = fetch_secondary_source()

        asn_database = build_asn_database(
            primary,
            secondary,
        )

        if not asn_database["asns"]:
            raise RuntimeError(
                "No Iranian ASNs were returned"
            )

        routed_asns = [
            item["asn"]
            for item in asn_database["asns"]
            if item["routed"]
        ]

        if not routed_asns:
            raise RuntimeError(
                "No routed Iranian ASNs were found"
            )

        asn_results = collect_asn_prefixes(
            routed_asns
        )

        cidr_database = build_cidr_database(
            asn_results
        )

        if not cidr_database["prefixes"]:
            raise RuntimeError(
                "No originated CIDR prefixes were returned"
            )

        cidr_database = apply_prefix_priority_and_shuffle(
            cidr_database
        )

        save_outputs(
            asn_database,
            cidr_database,
        )

        asn_stats = asn_database["statistics"]
        cidr_stats = cidr_database["statistics"]

        logger.info(
            "Iran network discovery completed successfully"
        )

        logger.info(
            "Registered ASNs: %s",
            asn_stats["total_registered"],
        )

        logger.info(
            "Routed ASNs: %s",
            asn_stats["routed"],
        )

        logger.info(
            "Non-routed ASNs: %s",
            asn_stats["non_routed"],
        )

        logger.info(
            "Unique CIDR prefixes: %s",
            cidr_stats["unique_prefixes"],
        )

        logger.info(
            "IPv4 prefixes: %s",
            cidr_stats["ipv4_prefixes"],
        )

        logger.info(
            "IPv6 prefixes: %s",
            cidr_stats["ipv6_prefixes"],
        )

        logger.info(
            "ASNs without prefixes: %s",
            cidr_stats["asns_without_prefixes"],
        )

    except Exception as error:
        logger.exception(
            "Iran network discovery failed: %s",
            error,
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
