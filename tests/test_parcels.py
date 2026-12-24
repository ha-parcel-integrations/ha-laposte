"""Tests for the pure parcel-mapping helpers.

These need no Home Assistant instance — the whole point of keeping
``parcels.py`` free of I/O is that the carrier-specific mapping (the part you
rewrite per carrier) can be tested as plain functions.
"""

from datetime import UTC, datetime, timedelta

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.laposte.const import (
    CAPABILITIES,
    CONF_DELIVERED_FILTER_AMOUNT,
    CONF_DELIVERED_FILTER_TYPE,
    DOMAIN,
    KNOWN_CAPABILITIES,
    PENDING_CAPABILITIES,
    ParcelStatus,
)
from custom_components.laposte.parcels import (
    apply_delivered_filter,
    build_history,
    format_dimensions,
    map_event_status,
    map_parcel_status,
    normalize_parcel,
    parse_iso,
    sort_parcels_by_ts,
    to_iso_timestamp,
)

from .payloads import active_sample, delivered_sample, event, pickup_sample

# ---------------------------------------------------------------------------
# map_parcel_status / map_event_status
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "product", "expected"),
    [
        ("EXPANN", "colissimo", ParcelStatus.REGISTERED),
        ("ACHNAT", "colissimo", ParcelStatus.IN_TRANSIT),
        ("AARAREF", "colissimo", ParcelStatus.PROBLEM),
        ("DESLIVD", "colissimo", ParcelStatus.DELIVERED),
        ("DESLIVHD", "colissimo", ParcelStatus.DELIVERED),
        ("DESMDREXP", "colissimo", ParcelStatus.RETURNING),
        ("DISINS", "colissimo", ParcelStatus.AT_PICKUP_POINT),
        ("DISMAD", "colissimo", ParcelStatus.AT_PICKUP_POINT),
        ("AARNAT", "colissimo", ParcelStatus.IN_TRANSIT),
        ("DESDHD", "colissimo", ParcelStatus.IN_TRANSIT),
        ("DISTOU", "colissimo", ParcelStatus.OUT_FOR_DELIVERY),
        ("DESBAL", "colissimo", ParcelStatus.DELIVERED),
        ("ET1", "chronopost", ParcelStatus.IN_TRANSIT),
        ("MD1", "chronopost", ParcelStatus.OUT_FOR_DELIVERY),
        ("AG1", "chronopost", ParcelStatus.AT_PICKUP_POINT),
        ("RE1", "chronopost", ParcelStatus.RETURNING),
        ("DI1", "chronopost", ParcelStatus.DELIVERED),
        ("MD1", "lettre et ppi import suivi", ParcelStatus.OUT_FOR_DELIVERY),
        ("DI1", "lettre et ppi import suivi", ParcelStatus.DELIVERED),
        ("ET3", "envoi international avec suivi", ParcelStatus.IN_TRANSIT),
        ("DI1", "envoi international avec suivi", ParcelStatus.DELIVERED),
        ("ET1", "envoi suivi", ParcelStatus.IN_TRANSIT),
        ("MD1", "envoi suivi", ParcelStatus.OUT_FOR_DELIVERY),
        ("DI1", "envoi suivi", ParcelStatus.DELIVERED),
    ],
)
def test_map_parcel_status_known(code, product, expected):
    assert map_parcel_status(code, product) == expected


def test_map_parcel_status_unknown_product_has_no_vocabulary(caplog):
    """A product we have never seen guesses nothing; it asks for a report."""
    assert map_parcel_status("DI1", "colipays") == ParcelStatus.UNKNOWN
    assert "issues/new" in caplog.text


def test_map_parcel_status_missing_is_unknown():
    assert map_parcel_status(None) == ParcelStatus.UNKNOWN
    assert map_parcel_status("") == ParcelStatus.UNKNOWN


def test_map_parcel_status_unmapped_is_unknown():
    assert map_parcel_status("TELEPORTED", "colissimo") == ParcelStatus.UNKNOWN


def test_map_event_status_missing_and_unmapped_are_none():
    """History keeps ``null`` rather than ``unknown`` so consumers can tell
    "no mapping" from "mapped to unknown"."""
    assert map_event_status(None) is None
    assert map_event_status("SOMETHING_NEW") is None
    assert map_event_status("DI1", "chronopost") == ParcelStatus.DELIVERED


def test_unmapped_status_warns_only_once(caplog):
    assert map_parcel_status("ABDUCTED", "colissimo") == ParcelStatus.UNKNOWN
    assert map_parcel_status("ABDUCTED", "colissimo") == ParcelStatus.UNKNOWN
    assert caplog.text.count("ABDUCTED") == 1
    assert "issues/new" in caplog.text


def test_unmapped_colissimo_state_falls_back_to_the_newest_mapped_event(caplog):
    raw = colissimo_pickup_sample()
    raw["currentState"] = {"code": "TELEPORTED", "shortLabel": "Somewhere new"}
    raw["event"][0]["group"] = "TELEPORTED"
    parcel = normalize_parcel(raw)
    assert parcel["status"] == ParcelStatus.OUT_FOR_DELIVERY
    assert parcel["raw_status"] == "Somewhere new"
    assert "status=TELEPORTED product=colissimo" in caplog.text


def test_unmapped_chronopost_event_falls_back_to_the_previous_one(caplog):
    raw = active_sample()
    raw["event"] = [event("ZZ9", "2026-04-29T10:00:00Z", "New"), *raw["event"]]
    assert normalize_parcel(raw)["status"] == ParcelStatus.OUT_FOR_DELIVERY
    assert "status=ZZ9 product=chronopost" in caplog.text


def test_unmapped_status_without_a_mapped_event_stays_unknown():
    raw = active_sample()
    raw["event"] = [event("ZZ9", "2026-04-29T10:00:00Z", "New")]
    assert normalize_parcel(raw)["status"] == ParcelStatus.UNKNOWN


# ---------------------------------------------------------------------------
# timestamp helpers
# ---------------------------------------------------------------------------


def test_parse_iso_handles_z_naive_and_garbage():
    assert parse_iso("2026-04-29T13:12:42Z").tzinfo is not None
    # A naive value is assumed UTC so mixed lists still sort.
    assert parse_iso("2026-04-29T13:12:42").tzinfo == UTC
    assert parse_iso("not-a-date") is None
    assert parse_iso(None) is None


def test_to_iso_timestamp_converts_epoch_milliseconds():
    assert to_iso_timestamp(1784203767167) == "2026-07-16T12:09:27.167000+00:00"
    assert to_iso_timestamp("2026-04-29T13:12:42Z") == "2026-04-29T13:12:42Z"
    assert to_iso_timestamp(None) is None
    assert to_iso_timestamp(10**20) is None  # out of range -> None, never raises


def test_format_dimensions_rounds_the_text():
    assert format_dimensions(27.9, 5.1, 27.9)["text"] == "28 x 5 x 28 cm"


def test_format_dimensions_needs_all_three_axes():
    assert format_dimensions(30, 20, 10) == {
        "length": 30,
        "width": 20,
        "height": 10,
        "text": "30 x 20 x 10 cm",
    }
    assert format_dimensions(30, None, 10) is None


# ---------------------------------------------------------------------------
# build_history
# ---------------------------------------------------------------------------


def test_build_history_orders_oldest_to_newest():
    history = build_history(delivered_sample()["event"], product="chronopost")
    assert len(history) == 4
    assert history[0]["raw_status"] == "Shipment announced"
    assert history[0]["status"] == ParcelStatus.IN_TRANSIT
    assert history[-1]["status"] == ParcelStatus.DELIVERED


def test_build_history_caps_to_max_events():
    events = [
        event("ET1", f"2026-04-{day:02d}T10:00:00Z", "moved") for day in range(1, 26)
    ]
    assert len(build_history(events, max_events=20)) == 20


def test_build_history_handles_missing_and_malformed():
    assert build_history(None) == []
    assert build_history([{"code": "ET1"}]) == []  # no timestamp
    assert build_history(["not-a-dict"]) == []


def test_build_history_keeps_unparseable_timestamp_last():
    history = build_history(
        [
            event("PC1", "2026-04-24T10:00:00Z", "fine"),
            event("ET1", "not-a-date", "odd"),
        ]
    )
    assert [entry["raw_status"] for entry in history] == ["fine", "odd"]


def test_build_history_falls_back_to_status_code_without_text():
    history = build_history([event("ET1", "2026-04-24T10:00:00Z", "")])
    assert history[0]["raw_status"] == "ET1"


# ---------------------------------------------------------------------------
# normalize_parcel — the canonical contract
# ---------------------------------------------------------------------------

CANONICAL_KEYS = [
    "carrier",
    "barcode",
    "sender",
    "receiver",
    "contents",
    "status",
    "raw_status",
    "delivered",
    "delivered_at",
    "planned_from",
    "planned_to",
    "pickup",
    "pickup_point",
    "url",
    "weight",
    "dimensions",
    "history",
    "raw",
]


def test_normalize_publishes_exactly_the_canonical_keys():
    """The aggregator and cross-carrier dashboards depend on this key set."""
    assert list(normalize_parcel(delivered_sample())) == CANONICAL_KEYS


def test_pending_capabilities_are_known_and_not_claimed():
    assert PENDING_CAPABILITIES <= KNOWN_CAPABILITIES
    assert not CAPABILITIES & PENDING_CAPABILITIES


def test_capabilities_are_known_values():
    """A typo here would silently misreport this carrier on the docs site."""
    assert CAPABILITIES <= KNOWN_CAPABILITIES


def test_capabilities_match_what_normalize_parcel_actually_returns():
    """Every declared CAPABILITIES entry must come true somewhere in a sample.

    Copy this test into a real carrier's own test_parcels.py verbatim — it
    stays correct for whatever subset of CAPABILITIES that carrier declares.
    """
    delivered = normalize_parcel(delivered_sample())
    windowed = normalize_parcel(colissimo_window_sample())
    pickup = normalize_parcel(colissimo_pickup_sample())
    with_history = normalize_parcel(delivered_sample(), include_history=True)

    if "weight" in CAPABILITIES:
        assert delivered["weight"] is not None
    if "dimensions" in CAPABILITIES:
        assert delivered["dimensions"] is not None
    if "delivery_window" in CAPABILITIES:
        assert (
            windowed["planned_from"] is not None or windowed["planned_to"] is not None
        )
    if "pickup_point" in CAPABILITIES:
        assert pickup["pickup_point"] is not None
    if "url" in CAPABILITIES:
        assert delivered["url"] is not None
    if "history" in CAPABILITIES:
        assert with_history["history"] is not None


def test_normalize_delivered_parcel():
    parcel = normalize_parcel(delivered_sample())
    assert parcel["carrier"] == "Chronopost"
    assert parcel["barcode"] == "EXAMPLE123456"
    assert parcel["sender"] == "Example Shop"
    assert parcel["receiver"] is None
    assert parcel["contents"] is None
    assert parcel["status"] == ParcelStatus.DELIVERED
    assert parcel["raw_status"] == "Delivered to the recipient"
    assert parcel["delivered"] is True
    assert parcel["delivered_at"] == "2026-04-29T13:12:42Z"
    # A delivered parcel drops its ETA — the window is meaningless once it has
    # arrived.
    assert parcel["planned_from"] is None
    assert parcel["planned_to"] is None
    assert (
        parcel["url"]
        == "https://www.laposte.fr/outils/suivre-vos-envois?code=EXAMPLE123456"
    )
    assert parcel["weight"] is None
    assert parcel["dimensions"] is None
    assert parcel["history"] is None  # opt-in, default off


def test_normalize_delivered_tracked_letter(caplog):
    """A tracked letter in the letterbox is delivered, not ``unknown``."""
    raw = delivered_sample()
    raw.update(
        {
            "product": "Lettre et PPI import suivi",
            "currentState": {
                "code": "DI1",
                "shortLabel": "Votre envoi a été distribué dans votre boîte aux lettres.",
            },
            "event": [
                event(
                    "DI1",
                    "2026-11-19T11:02:00Z",
                    "Votre envoi a été distribué dans votre boîte aux lettres.",
                ),
                event(
                    "MD1",
                    "2026-11-19T07:30:00Z",
                    "Votre envoi est en cours de livraison.",
                ),
            ],
        }
    )
    parcel = normalize_parcel(raw, include_history=True)
    assert parcel["status"] == ParcelStatus.DELIVERED
    assert parcel["delivered"] is True
    assert parcel["carrier"] == "La Poste"
    assert [entry["status"] for entry in parcel["history"]] == [
        ParcelStatus.OUT_FOR_DELIVERY,
        ParcelStatus.DELIVERED,
    ]
    assert "issues/new" not in caplog.text


def test_normalize_delivered_international_letter(caplog):
    """An "envoi international avec suivi" in the letterbox is delivered."""
    raw = delivered_sample()
    raw.update(
        {
            "product": "Envoi international avec suivi",
            "productCode": "LV",
            "isFinal": True,
            "deliveryDate": "2026-11-28T13:39:31+01:00",
            "currentState": {
                "stepId": 5,
                "code": "DESBAL",
                "shortLabel": "Votre envoi a été distribué dans votre boîte aux lettres.",
            },
            "event": [
                {
                    "group": "DESBAL",
                    "code": "DI1",
                    "label": "Votre envoi a été distribué dans la boîte à lettres.",
                    "date": "2026-11-28T13:39:31+01:00",
                },
                {
                    "group": "DISTOU",
                    "code": "MD1",
                    "label": "Votre envoi est sur son site de distribution.",
                    "date": "2026-11-28T06:55:08+01:00",
                },
                {
                    "group": "ACHNAT",
                    "code": "ET1",
                    "label": "Votre envoi est en transit sur nos plateformes logistiques.",
                    "date": "2026-11-27T14:59:34+01:00",
                },
                {
                    "group": "ACHFR",
                    "code": "ET3",
                    "label": "Votre envoi vient d'arriver en France.",
                    "date": "2026-11-26T16:12:56+01:00",
                },
            ],
        }
    )
    parcel = normalize_parcel(raw, include_history=True)
    assert parcel["status"] == ParcelStatus.DELIVERED
    assert parcel["delivered"] is True
    assert parcel["delivered_at"] == "2026-11-28T13:39:31+01:00"
    assert parcel["carrier"] == "La Poste"
    assert [entry["status"] for entry in parcel["history"]] == [
        ParcelStatus.IN_TRANSIT,
        ParcelStatus.IN_TRANSIT,
        ParcelStatus.OUT_FOR_DELIVERY,
        ParcelStatus.DELIVERED,
    ]
    assert "issues/new" not in caplog.text


def test_normalize_history_is_opt_in():
    parcel = normalize_parcel(delivered_sample(), include_history=True)
    assert len(parcel["history"]) == 4
    assert parcel["history"][0]["status"] == ParcelStatus.IN_TRANSIT


def colissimo_window_sample() -> dict:
    """A moving Colissimo parcel in the shape seen live: the slot hours carry
    the lookup day, estimDate the delivery day at 01:00."""
    return {
        "inputIdShip": "EW000000000FR",
        "product": "colissimo",
        "isFinal": False,
        "estimDate": "2026-08-07T01:00:00+02:00",
        "estimHourMin": "2026-08-06T08:00:00+02:00",
        "estimHourMax": "2026-08-06T12:00:00+02:00",
        "currentState": {"code": "ACHNAT"},
        "event": [
            {"date": "2026-08-06T10:00:00+02:00", "group": "ACHNAT", "code": "ET1"}
        ],
    }


def test_normalize_active_parcel_without_estimate_has_no_window():
    parcel = normalize_parcel(active_sample())
    assert parcel["status"] == ParcelStatus.OUT_FOR_DELIVERY
    assert parcel["delivered"] is False
    assert parcel["planned_from"] is None
    assert parcel["planned_to"] is None


def test_colissimo_window_takes_the_estim_date_day(caplog):
    """The slot hours keep their time but move to the day estimDate names."""
    parcel = normalize_parcel(colissimo_window_sample())
    assert parcel["planned_from"] == "2026-08-07T08:00:00+02:00"
    assert parcel["planned_to"] == "2026-08-07T12:00:00+02:00"
    assert "estimDate outside the confirmed case" not in caplog.text


def test_colissimo_window_already_on_the_estim_date_day_is_unchanged():
    raw = colissimo_window_sample()
    raw["estimHourMin"] = "2026-08-07T08:00:00+02:00"
    raw["estimHourMax"] = "2026-08-07T12:00:00+02:00"
    parcel = normalize_parcel(raw)
    assert parcel["planned_from"] == "2026-08-07T08:00:00+02:00"
    assert parcel["planned_to"] == "2026-08-07T12:00:00+02:00"


def test_colissimo_window_takes_the_estim_date_offset_across_a_clock_change():
    """A lookup in summer time for a delivery in winter time keeps 08:00 local."""
    raw = colissimo_window_sample()
    raw["estimDate"] = "2026-10-26T01:00:00+01:00"
    raw["estimHourMin"] = "2026-10-24T08:00:00+02:00"
    raw["estimHourMax"] = "2026-10-24T12:00:00+02:00"
    parcel = normalize_parcel(raw)
    assert parcel["planned_from"] == "2026-10-26T08:00:00+01:00"
    assert parcel["planned_to"] == "2026-10-26T12:00:00+01:00"


def test_colissimo_window_keeps_hours_without_estim_date():
    raw = colissimo_window_sample()
    del raw["estimDate"]
    parcel = normalize_parcel(raw)
    assert parcel["planned_from"] == "2026-08-06T08:00:00+02:00"
    assert parcel["planned_to"] == "2026-08-06T12:00:00+02:00"


def test_colissimo_estim_date_alone_is_no_window():
    """estimDate sits at 01:00: it names a day, not a time to show."""
    raw = colissimo_window_sample()
    del raw["estimHourMin"], raw["estimHourMax"]
    parcel = normalize_parcel(raw)
    assert parcel["planned_from"] is None
    assert parcel["planned_to"] is None


def test_delivered_colissimo_has_no_window():
    raw = colissimo_window_sample()
    raw.update(
        {
            "isFinal": True,
            "currentState": {"code": "DESLIVD"},
            "event": [
                {
                    "date": "2026-08-07T10:00:00+02:00",
                    "group": "DESLIVD",
                    "code": "DI1",
                }
            ],
        }
    )
    parcel = normalize_parcel(raw)
    assert parcel["delivered"] is True
    assert parcel["planned_from"] is None
    assert parcel["planned_to"] is None


def test_normalize_pickup_parcel():
    parcel = normalize_parcel(pickup_sample())
    assert parcel["status"] == ParcelStatus.AT_PICKUP_POINT
    assert parcel["pickup"] is True
    assert parcel["pickup_point"] is None


def colissimo_pickup_sample() -> dict:
    """A Colissimo parcel waiting at its pickup point, in the shape seen live."""
    return {
        "inputIdShip": "9M00000000000",
        "product": "colissimo",
        "isFinal": False,
        "currentState": {
            "code": "DISMAD",
            "shortLabel": " Colis disponible en point de retrait",
        },
        "contextData": {
            "removalPoint": {
                "idPoint": "000000",
                "type": "LP",
                "isPickUp": False,
                "name": "RELAIS EXEMPLE ",
            }
        },
        "event": [
            {
                "group": "DISMAD",
                "code": "AG1",
                "date": "2026-12-09T10:30:00+01:00",
                "label": "Votre Colissimo vous attend dans votre point de retrait.",
            },
            {
                "group": "DISTOU",
                "code": "MD1",
                "date": "2026-12-09T08:16:38+01:00",
                "label": "Votre colis est sur son site de distribution.",
            },
        ],
    }


def test_normalize_colissimo_parcel_at_pickup_point():
    parcel = normalize_parcel(colissimo_pickup_sample(), include_history=True)
    assert parcel["status"] == ParcelStatus.AT_PICKUP_POINT
    assert parcel["pickup"] is True
    assert parcel["pickup_point"] == "RELAIS EXEMPLE"
    assert parcel["history"][-1]["status"] == ParcelStatus.AT_PICKUP_POINT


def test_removal_point_is_ignored_on_a_home_delivery():
    raw = colissimo_pickup_sample()
    raw["currentState"] = {"code": "DISTOU"}
    raw["event"] = raw["event"][1:]
    parcel = normalize_parcel(raw)
    assert parcel["pickup"] is False
    assert parcel["pickup_point"] is None


def test_normalize_collected_relay_parcel_keeps_pickup():
    raw = {
        "inputIdShip": "EXAMPLE000001",
        "product": "colissimo",
        "isFinal": True,
        "currentState": {"code": "DESLIVHD", "shortLabel": "Collected"},
        "event": [
            {"group": "DESLIVHD", "date": "2026-04-29T13:12:42Z", "label": "Collected"},
            {"group": "ACHNAT", "date": "2026-04-28T08:00:00Z", "label": "In transit"},
        ],
    }
    parcel = normalize_parcel(raw)
    assert parcel["status"] == ParcelStatus.DELIVERED
    assert parcel["pickup"] is True
    assert parcel["pickup_point"] is None
    assert parcel["planned_from"] is None


def test_normalize_pending_placeholder():
    """A tracked-but-not-yet-scanned code still yields a full parcel dict."""
    parcel = normalize_parcel({"inputIdShip": "EXAMPLE000001"})
    assert parcel["status"] == ParcelStatus.UNKNOWN
    assert parcel["delivered"] is False
    assert parcel["raw_status"] is None
    assert parcel["weight"] is None
    assert parcel["dimensions"] is None
    assert parcel["history"] is None


def test_normalize_blank_fields_become_none():
    raw = active_sample()
    raw["contextData"] = {"merchantName": ""}
    parcel = normalize_parcel(raw)
    assert parcel["sender"] is None
    assert parcel["receiver"] is None


def test_normalize_keeps_raw_payload():
    raw = active_sample()
    assert normalize_parcel(raw)["raw"] is raw


def test_normalize_falls_back_to_status_code_without_text():
    raw = active_sample()
    raw["currentState"] = {"code": "MD1"}
    raw["event"] = [{"code": "MD1", "date": "2026-04-29T08:46:00Z"}]
    assert normalize_parcel(raw)["raw_status"] == "MD1"


def test_colissimo_uses_current_state_not_newest_event():
    raw = {
        "inputIdShip": "EW000000000FR",
        "product": "colissimo",
        "currentState": {"code": "DISIECHEC", "shortLabel": "Échec"},
        "event": [
            {
                "date": "2026-08-06T10:00:00+02:00",
                "group": "ACHNAT",
                "code": "ET1",
                "label": "Transit",
            },
            {
                "date": "2026-04-20T10:00:00+02:00",
                "group": "DISIECHEC",
                "code": "MD3",
                "label": "Échec",
            },
        ],
    }
    parcel = normalize_parcel(raw, include_history=True)
    assert parcel["carrier"] == "Colissimo"
    assert parcel["status"] == ParcelStatus.PROBLEM
    assert parcel["history"][-1]["status"] == ParcelStatus.IN_TRANSIT


def test_colissimo_empty_current_state_code_warns_once(caplog):
    raw = {
        "inputIdShip": "EW000000000FR",
        "product": "colissimo",
        "currentState": {"code": ""},
        "event": [
            {
                "date": "2026-08-06T10:00:00+02:00",
                "group": "ACHNAT",
                "code": "ET1",
                "label": "Transit",
            },
        ],
    }
    parcel = normalize_parcel(raw)
    assert parcel["status"] == ParcelStatus.IN_TRANSIT  # falls back to newest group
    normalize_parcel(raw)
    assert caplog.text.count("currentState.code was empty or missing") == 1


def test_is_final_not_delivered_warns_once(caplog):
    raw = {
        "inputIdShip": "EW000000000FR",
        "product": "colissimo",
        "isFinal": True,
        "currentState": {"code": "ACHNAT"},
        "event": [
            {"date": "2026-08-06T10:00:00+02:00", "group": "ACHNAT", "code": "ET1"}
        ],
    }
    normalize_parcel(raw)
    normalize_parcel(raw)
    assert caplog.text.count("isFinal without a delivered status") == 1


def test_is_final_delivered_does_not_warn(caplog):
    raw = {
        "inputIdShip": "EW000000000FR",
        "product": "colissimo",
        "isFinal": True,
        "currentState": {"code": "DESLIVD"},
        "event": [
            {"date": "2026-08-06T10:00:00+02:00", "group": "DESLIVD", "code": "DI1"}
        ],
    }
    normalize_parcel(raw)
    assert "isFinal without a delivered status" not in caplog.text


def test_unexpected_estim_date_warns_once_on_chronopost(caplog):
    """Chronopost triggers a one-shot warning; a moving Colissimo parcel's
    estimDate is the confirmed delivery-window case and stays silent."""
    chronopost_raw = {
        "inputIdShip": "13199341485349",
        "product": "chronopost",
        "estimDate": "2026-08-10T10:00:00Z",
        "currentState": {},
        "event": [{"date": "2026-08-06T10:00:00+02:00", "code": "PC1"}],
    }
    colissimo_raw = {
        "inputIdShip": "EW000000000FR",
        "product": "colissimo",
        "estimDate": "2026-08-10T10:00:00Z",
        "isFinal": False,
        "currentState": {"code": "ACHNAT"},
        "event": [
            {"date": "2026-08-06T10:00:00+02:00", "group": "ACHNAT", "code": "ET1"}
        ],
    }
    normalize_parcel(colissimo_raw)
    assert "estimDate outside the confirmed case" not in caplog.text
    normalize_parcel(chronopost_raw)
    normalize_parcel(chronopost_raw)
    assert caplog.text.count("estimDate outside the confirmed case") == 1


def test_estim_date_on_delivered_colissimo_does_not_warn(caplog):
    raw = {
        "inputIdShip": "EW000000000FR",
        "product": "colissimo",
        "estimDate": "2026-08-10T10:00:00Z",
        "isFinal": True,
        "currentState": {"code": "DESLIVD"},
        "event": [
            {"date": "2026-08-06T10:00:00+02:00", "group": "DESLIVD", "code": "DI1"}
        ],
    }
    normalize_parcel(raw)
    assert "estimDate outside the confirmed case" not in caplog.text


def test_is_parcel_back_warns_once(caplog):
    raw = {
        "inputIdShip": "EW000000000FR",
        "product": "colissimo",
        "currentState": {"code": "ACHNAT"},
        "contextData": {"isParcelBack": True},
        "event": [
            {"date": "2026-08-06T10:00:00+02:00", "group": "ACHNAT", "code": "ET1"}
        ],
    }
    normalize_parcel(raw)
    normalize_parcel(raw)
    assert caplog.text.count("isParcelBack") == 1


def test_merchant_name_populates_sender_without_warning(caplog):
    raw = {
        "inputIdShip": "EW000000000FR",
        "product": "colissimo",
        "currentState": {"code": "ACHNAT"},
        "contextData": {"merchantName": "A Real Shop"},
        "event": [
            {"date": "2026-08-06T10:00:00+02:00", "group": "ACHNAT", "code": "ET1"}
        ],
    }
    parcel = normalize_parcel(raw)
    assert parcel["sender"] == "A Real Shop"
    assert (
        "merchantName" not in caplog.text
    )  # confirmed live, no longer a one-shot warning


def test_chronopost_return_is_sticky_and_barcode_keeps_input_code():
    raw = {
        "inputIdShip": "13199341485349",
        "trackingNumber": "13199341485349",
        "idShip": "13199341485349X",
        "product": "chronopost",
        "currentState": {"shortLabel": "Retour"},
        "event": [
            {"date": "2026-08-06T10:00:00+02:00", "code": "ET1", "label": "Transit"},
            {
                "date": "2026-08-05T10:00:00+02:00",
                "code": "RE1",
                "label": "Retour expéditeur",
            },
        ],
    }
    parcel = normalize_parcel(raw)
    assert parcel["carrier"] == "Chronopost"
    assert parcel["barcode"] == "13199341485349"
    assert parcel["status"] == ParcelStatus.RETURNING


def test_chronopost_delivery_after_return_is_back_at_sender(caplog):
    raw = {
        "inputIdShip": "NX015112811JB",
        "idShip": "NX015112811JB",
        "product": "chronopost",
        "isFinal": True,
        "deliveryDate": "2026-09-14T09:21:00+02:00",
        "currentState": {
            "stepId": 5,
            "shortLabel": "En transit retour vers l'expéditeur",
        },
        "event": [
            {"date": "2026-09-14T09:21:00+02:00", "code": "DI1"},
            {"date": "2026-09-12T01:00:00+02:00", "code": "ET1"},
            {"date": "2026-09-11T06:48:00+02:00", "code": "RE1"},
            {"date": "2026-09-09T08:23:00+02:00", "code": "MD3"},
            {"date": "2026-09-09T07:32:00+02:00", "code": "MD1"},
            {"date": "2026-09-07T13:30:00+02:00", "code": "DR1"},
        ],
    }
    parcel = normalize_parcel(raw)
    assert parcel["status"] == ParcelStatus.RETURNING
    assert parcel["delivered"] is True
    assert parcel["delivered_at"] == "2026-09-14T09:21:00+02:00"
    assert "isFinal" not in caplog.text


def test_chronopost_delivery_before_return_is_not_back_at_sender():
    raw = {
        "inputIdShip": "NX0",
        "product": "chronopost",
        "event": [
            {"date": "2026-09-12T01:00:00+02:00", "code": "RE1"},
            {"date": "2026-09-11T06:48:00+02:00", "code": "DI1"},
        ],
    }
    parcel = normalize_parcel(raw)
    assert parcel["status"] == ParcelStatus.RETURNING
    assert parcel["delivered"] is False


# ---------------------------------------------------------------------------
# sort_parcels_by_ts
# ---------------------------------------------------------------------------


def test_sort_parcels_ascending_puts_unparseable_last():
    parcels = [
        {"barcode": "a", "planned_from": "2026-05-02T10:00:00Z"},
        {"barcode": "b", "planned_from": None},
        {"barcode": "c", "planned_from": "2026-05-01T10:00:00Z"},
    ]
    ordered = [p["barcode"] for p in sort_parcels_by_ts(parcels, "planned_from")]
    assert ordered == ["c", "a", "b"]


def test_sort_parcels_descending_still_puts_unparseable_last():
    parcels = [
        {"barcode": "a", "delivered_at": "2026-05-02T10:00:00Z"},
        {"barcode": "b", "delivered_at": "nonsense"},
        {"barcode": "c", "delivered_at": "2026-05-01T10:00:00Z"},
    ]
    ordered = [
        p["barcode"]
        for p in sort_parcels_by_ts(parcels, "delivered_at", descending=True)
    ]
    assert ordered == ["a", "c", "b"]


# ---------------------------------------------------------------------------
# apply_delivered_filter
# ---------------------------------------------------------------------------


def _entry(filter_type: str, amount: int) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        options={
            CONF_DELIVERED_FILTER_TYPE: filter_type,
            CONF_DELIVERED_FILTER_AMOUNT: amount,
        },
        unique_id=DOMAIN,
    )


def _delivered_pair() -> list[dict]:
    now = datetime.now(UTC)
    return [
        {"barcode": "RECENT", "delivered_at": (now - timedelta(days=1)).isoformat()},
        {"barcode": "OLD", "delivered_at": (now - timedelta(days=30)).isoformat()},
    ]


def test_delivered_filter_by_days():
    kept = apply_delivered_filter(_delivered_pair(), _entry("days", 7))
    assert [p["barcode"] for p in kept] == ["RECENT"]


def test_delivered_filter_by_count():
    parcels = _delivered_pair()
    assert apply_delivered_filter(parcels, _entry("parcels", 1)) == parcels[:1]


def test_delivered_filter_keeps_unparseable_timestamp():
    """Better to show a parcel with a broken date than to silently drop it."""
    parcels = [{"barcode": "WEIRD", "delivered_at": "nonsense"}]
    assert apply_delivered_filter(parcels, _entry("days", 7)) == parcels
