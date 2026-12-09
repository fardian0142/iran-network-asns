
import unittest

from main import (
    build_database,
    get_country_asns_data,
    get_country_resource_asns,
    parse_asn_values,
)


class ASNDiscoveryTests(unittest.TestCase):

    def test_parse_asn_values(self):
        value = (
            "{AsnSingle(12345), "
            "AsnSingle(67890)}"
        )

        self.assertEqual(
            parse_asn_values(value),
            {12345, 67890},
        )

    def test_parse_asn_list(self):
        value = [
            "AS12345",
            "AS67890",
            "AS12345",
        ]

        self.assertEqual(
            parse_asn_values(value),
            {12345, 67890},
        )

    def test_country_asns_response(self):
        payload = {
            "data": {
                "countries": [
                    {
                        "resource": "IR",
                        "stats": {
                            "registered": 3,
                            "routed": 2,
                        },
                        "routed": (
                            "{AsnSingle(12345), "
                            "AsnSingle(67890)}"
                        ),
                        "non_routed": (
                            "{AsnSingle(54321)}"
                        ),
                    }
                ],
                "latest_time": "2026-12-07T00:00:00",
                "query_time": "2026-12-07T00:00:00",
            }
        }

        result = get_country_asns_data(payload)

        self.assertEqual(
            result["registered"],
            {12345, 67890, 54321},
        )

        self.assertEqual(
            result["routed"],
            {12345, 67890},
        )

        self.assertEqual(
            result["non_routed"],
            {54321},
        )

    def test_country_resource_response(self):
        payload = {
            "data": {
                "resources": {
                    "asn": [
                        "AS12345",
                        "AS67890",
                        "AS99999",
                    ]
                }
            }
        }

        result = get_country_resource_asns(payload)

        self.assertEqual(
            result,
            {12345, 67890, 99999},
        )

    def test_build_database(self):
        primary = {
            "registered": {12345, 67890},
            "routed": {12345},
            "non_routed": {67890},
            "stats": {
                "registered": 2,
                "routed": 1,
            },
            "latest_time": "2026-12-07T00:00:00",
            "query_time": "2026-12-07T00:00:00",
        }

        secondary = {12345, 99999}

        database = build_database(
            primary,
            secondary,
        )

        self.assertEqual(
            database["country"],
            "IR",
        )

        self.assertEqual(
            database["statistics"]["total_registered"],
            3,
        )

        self.assertEqual(
            database["statistics"]["routed"],
            1,
        )

        self.assertEqual(
            database["statistics"]["secondary_only"],
            1,
        )

        self.assertEqual(
            [item["asn"] for item in database["asns"]],
            [12345, 67890, 99999],
        )

        self.assertTrue(
            all(
                item["country"] == "IR"
                for item in database["asns"]
            )
        )


if __name__ == "__main__":
    unittest.main()
