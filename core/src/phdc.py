"""Constantes e codec APDU do PHDC (ISO/IEEE 11073-20601 / 11073-10417).

This module is **pure**: only constants and encode/decode functions, no I/O
and no ``usb`` import. Everything here is testable without hardware.

Fontes das constantes:

* ``Tidepool``  — driver JS ``lib/drivers/roche/accuChekUSB.js`` do
  repository ``tidepool-org/uploader``. Where the protocol was originally descrito.
* ``emogenet``  — port C++17/libusb-1.0 port of the driver above, repository
  ``https://github.com/emogenet/accuchek`` (``main.cpp``). It is the
  most complete reference: full APDU flow with hexdump of each phase.
* ``ISO 11073`` — standard MDC nomenclature for what is not in the two above.
"""

from __future__ import annotations

import struct
from typing import Final

# ---------------------------------------------------------------------------
# APDU types (2-byte big-endian field at the start of every message)
# ---------------------------------------------------------------------------

APDU_TYPE_ASSOCIATION_REQUEST: Final = 0xE200
"""``E2 00`` — association request. **Sent by the meter**, not by the host."""

APDU_TYPE_ASSOCIATION_RESPONSE: Final = 0xE300
"""``E3 00`` — association response (pairing confirmation). Sent by the host."""

APDU_TYPE_ASSOCIATION_RELEASE_REQUEST: Final = 0xE400
"""``E4 00`` — association release request. Sent by the host."""

APDU_TYPE_ASSOCIATION_RELEASE_RESPONSE: Final = 0xE500
"""``E5 00`` — association release response. Sent by the meter."""

APDU_TYPE_ASSOCIATION_ABORT: Final = 0xE600
"""``E6 00`` — abort. **NUNCA enviar** neste projeto."""

APDU_TYPE_PRESENTATION_APDU: Final = 0xE700
"""``E7 00`` — APDU de dados (GET, ACTION, eventos, ACKs)."""

# ---------------------------------------------------------------------------
# Data choices (2 bytes, offset 8 do APDU de dados)
# ---------------------------------------------------------------------------

DATA_ADPU_INVOKE_EVENT_NOTIFICATION: Final = 0x0101
"""Meter notification awaiting ACK."""

DATA_ADPU_INVOKE_GET: Final = 0x0103
"""Leitura de atributos (GET)."""

DATA_ADPU_INVOKE_CONFIRMED_ACTION: Final = 0x0107
"""Confirmed ACTION response — GET_INFO, TRIG_XFER, SET_TIME…"""

DATA_ADPU_RESPONSE_CONFIRMED_EVENT_REPORT: Final = 0x0201
"""Notification ACK — also used to confirm config info and segments."""

DATA_ADPU_RESPONSE_GET: Final = 0x0203
"""Resposta a um GET."""

DATA_ADPU_RESPONSE_CONFIRMED_ACTION: Final = 0x0207
"""Resposta a uma ACTION."""

# ---------------------------------------------------------------------------
# Event types (2 bytes)
# ---------------------------------------------------------------------------

EVENT_TYPE_MDC_NOTI_CONFIG: Final = 0x0D1C
"""``MDC_NOTI_CONFIG`` — the meter announces its extended configuration."""

EVENT_TYPE_MDC_NOTI_SEGMENT_DATA: Final = 0x0D21
"""``MDC_NOTI_SEGMENT_DATA`` — o aparelho anuncia os dados de um segmento."""

# ---------------------------------------------------------------------------
# Action types (2 bytes)
# ---------------------------------------------------------------------------

ACTION_TYPE_MDC_ACT_SEG_GET_INFO: Final = 0x0C0D
"""``MDC_ACT_SEG_GET_INFO`` — request segment info."""

ACTION_TYPE_MDC_ACT_SEG_TRIG_XFER: Final = 0x0C1C
"""``MDC_ACT_SEG_TRIG_XFER`` — trigger segment transfer."""

ACTION_TYPE_MDC_ACT_SEG_GET_ID_LIST: Final = 0x0C1E
"""``MDC_ACT_SEG_GET_ID_LIST`` — pede a lista de segmentos."""

ACTION_TYPE_MDC_ACT_SEG_SET_TIME: Final = 0x0C17
"""``MDC_ACT_SEG_SET_TIME`` — **FORBIDDEN**: sets the meter clock.

The Tidepool driver uses this to sync the time. This project is read-only
and must never alter the meter's internal clock.
"""

# ---------------------------------------------------------------------------
# Response codes (data-response field at offset 20 of the response APDU)
# ---------------------------------------------------------------------------

DATA_RESPONSE_TRANSFER_SUCCESSFUL: Final = 0
"""Transfer completed successfully."""

DATA_RESPONSE_NO_SUCH_SEGMENT: Final = 1
"""Requested segment does not exist."""

DATA_RESPONSE_TRY_AGAIN_LATER: Final = 2
"""O aparelho pede para tentar de novo mais tarde."""

DATA_RESPONSE_SEGMENT_EMPTY: Final = 3
"""Requested segment exists but is empty (no readings)."""

DATA_RESPONSE_FAILED_TO_RETRIEVE: Final = 512
"""Falha ao recuperar o segmento."""


def data_response_name(code: int) -> str:
    """Return a human-readable name for a data-response code.

    >>> data_response_name(3)
    'Segment is empty'
    """
    return {
        DATA_RESPONSE_TRANSFER_SUCCESSFUL: "Transfer successful",
        DATA_RESPONSE_NO_SUCH_SEGMENT: "No such segment",
        DATA_RESPONSE_TRY_AGAIN_LATER: "Try again later",
        DATA_RESPONSE_SEGMENT_EMPTY: "Segment is empty",
        DATA_RESPONSE_FAILED_TO_RETRIEVE: "Failed to retrieve segment",
    }.get(code, f"Unknown ({code})")

#: Actions this client must never send.
FORBIDDEN_ACTIONS: Final = frozenset({ACTION_TYPE_MDC_ACT_SEG_SET_TIME})

# ---------------------------------------------------------------------------
# Nomenclatura MDC (objetos, classes e atributos)
# ---------------------------------------------------------------------------

MDC_LIST: Final[tuple[tuple[str, int], ...]] = (
    ("MDC_MOC_VMO_METRIC", 4),
    ("MDC_MOC_VMO_METRIC_ENUM", 5),
    ("MDC_MOC_VMO_METRIC_NU", 6),
    ("MDC_MOC_VMO_METRIC_SA_RT", 9),
    ("MDC_MOC_SCAN", 16),
    ("MDC_MOC_SCAN_CFG", 17),
    ("MDC_MOC_SCAN_CFG_EPI", 18),
    ("MDC_MOC_SCAN_CFG_PERI", 19),
    ("MDC_MOC_VMS_MDS_SIMP", 37),
    ("MDC_MOC_VMO_PMSTORE", 61),
    ("MDC_MOC_PM_SEGMENT", 62),
    ("MDC_ATTR_CONFIRM_MODE", 2323),
    ("MDC_ATTR_CONFIRM_TIMEOUT", 2324),
    ("MDC_ATTR_TRANSPORT_TIMEOUT", 2694),
    ("MDC_ATTR_ID_HANDLE", 2337),
    ("MDC_ATTR_ID_INSTNO", 2338),
    ("MDC_ATTR_ID_LABEL_STRING", 2343),
    ("MDC_ATTR_ID_MODEL", 2344),
    ("MDC_ATTR_ID_PHYSIO", 2347),
    ("MDC_ATTR_ID_PROD_SPECN", 2349),
    ("MDC_ATTR_ID_TYPE", 2351),
    ("MDC_ATTR_METRIC_STORE_CAPAC_CNT", 2369),
    ("MDC_ATTR_METRIC_STORE_SAMPLE_ALG", 2371),
    ("MDC_ATTR_METRIC_STORE_USAGE_CNT", 2372),
    ("MDC_ATTR_MSMT_STAT", 2375),
    ("MDC_ATTR_NU_ACCUR_MSMT", 2378),
    ("MDC_ATTR_NU_CMPD_VAL_OBS", 2379),
    ("MDC_ATTR_NU_VAL_OBS", 2384),
    ("MDC_ATTR_NUM_SEG", 2385),
    ("MDC_ATTR_OP_STAT", 2387),
    ("MDC_ATTR_POWER_STAT", 2389),
    ("MDC_ATTR_SA_SPECN", 2413),
    ("MDC_ATTR_SCALE_SPECN_I16", 2415),
    ("MDC_ATTR_SCALE_SPECN_I32", 2416),
    ("MDC_ATTR_SCALE_SPECN_I8", 2417),
    ("MDC_ATTR_SCAN_REP_PD", 2421),
    ("MDC_ATTR_SEG_USAGE_CNT", 2427),
    ("MDC_ATTR_SYS_ID", 2436),
    ("MDC_ATTR_SYS_TYPE", 2438),
    ("MDC_ATTR_TIME_ABS", 2439),
    ("MDC_ATTR_TIME_BATT_REMAIN", 2440),
    ("MDC_ATTR_TIME_END_SEG", 2442),
    ("MDC_ATTR_TIME_PD_SAMP", 2445),
    ("MDC_ATTR_TIME_REL", 2447),
    ("MDC_ATTR_TIME_STAMP_ABS", 2448),
    ("MDC_ATTR_TIME_STAMP_REL", 2449),
    ("MDC_ATTR_TIME_START_SEG", 2450),
    ("MDC_ATTR_TX_WIND", 2453),
    ("MDC_ATTR_UNIT_CODE", 2454),
    ("MDC_ATTR_UNIT_LABEL_STRING", 2457),
    ("MDC_ATTR_VAL_BATT_CHARGE", 2460),
    ("MDC_ATTR_VAL_ENUM_OBS", 2462),
    ("MDC_ATTR_TIME_REL_HI_RES", 2536),
    ("MDC_ATTR_TIME_STAMP_REL_HI_RES", 2537),
    ("MDC_ATTR_DEV_CONFIG_ID", 2628),
    ("MDC_ATTR_MDS_TIME_INFO", 2629),
    ("MDC_ATTR_METRIC_SPEC_SMALL", 2630),
    ("MDC_ATTR_SOURCE_HANDLE_REF", 2631),
    ("MDC_ATTR_SIMP_SA_OBS_VAL", 2632),
    ("MDC_ATTR_ENUM_OBS_VAL_SIMP_OID", 2633),
    ("MDC_ATTR_ENUM_OBS_VAL_SIMP_STR", 2634),
    ("MDC_REG_CERT_DATA_LIST", 2635),
    ("MDC_ATTR_NU_VAL_OBS_BASIC", 2636),
    ("MDC_ATTR_PM_STORE_CAPAB", 2637),
    ("MDC_ATTR_PM_SEG_MAP", 2638),
    ("MDC_ATTR_PM_SEG_PERSON_ID", 2639),
    ("MDC_ATTR_SEG_STATS", 2640),
    ("MDC_ATTR_SEG_FIXED_DATA", 2641),
    ("MDC_ATTR_SCAN_HANDLE_ATTR_VAL_MAP", 2643),
    ("MDC_ATTR_SCAN_REP_PD_MIN", 2644),
    ("MDC_ATTR_ATTRIBUTE_VAL_MAP", 2645),
    ("MDC_ATTR_NU_VAL_OBS_SIMP", 2646),
    ("MDC_ATTR_PM_STORE_LABEL_STRING", 2647),
    ("MDC_ATTR_PM_SEG_LABEL_STRING", 2648),
    ("MDC_ATTR_TIME_PD_MSMT_ACTIVE", 2649),
    ("MDC_ATTR_SYS_TYPE_SPEC_LIST", 2650),
    ("MDC_ATTR_METRIC_ID_PART", 2655),
    ("MDC_ATTR_ENUM_OBS_VAL_PART", 2656),
    ("MDC_ATTR_SUPPLEMENTAL_TYPES", 2657),
    ("MDC_ATTR_TIME_ABS_ADJUST", 2658),
    ("MDC_ATTR_CLEAR_TIMEOUT", 2659),
    ("MDC_ATTR_TRANSFER_TIMEOUT", 2660),
    ("MDC_ATTR_ENUM_OBS_VAL_SIMP_BIT_STR", 2661),
    ("MDC_ATTR_ENUM_OBS_VAL_SIMP_BASIC_BIT_STR", 2662),
    ("MDC_ATTR_NU_CMPD_VAL_OBS_BASIC", 2677),
    ("MDC_ATTR_NU_CMPD_VAL_OBS_SIMP", 2676),
    ("MDC_ATTR_ID_PHYSIO_LIST", 2678),
    ("MDC_ATTR_SCAN_HANDLE_LIST", 2679),
    ("MDC_ATTR_TIME_BO", 2689),
    ("MDC_ATTR_TIME_STAMP_BO", 2690),
    ("MDC_ATTR_TIME_START_SEG_BO", 2691),
    ("MDC_ATTR_TIME_END_SEG_BO", 2692),
    ("MDC_ATTR_TIME_STAMP_BO", 2693),
    ("MDC_ATTR_INPUT_DEVTYPE_LIST", 2674),
    ("MDC_ATTR_UNIT_SPECN", 2422),
)
"""MDC constants extracted from the ``MDC_LIST`` of ``emogenet/accuchek``.

The C++ uses X-macros to generate the enum and reverse-lookup; here the same
list becomes a tuple of pairs.
"""

#: Reverse index value -> name, for readable log output.
MDC_BY_VALUE: Final[dict[int, str]] = {value: name for name, value in MDC_LIST}

#: Objetos/atributos usados no fluxo deste cliente.
MDC_MOC_VMS_MDS_SIMP: Final = 37
"""Simplified Medical Device System — the meter itself (handle 0)."""

MDC_MOC_VMO_PMSTORE: Final = 61
"""Persistent Metric Store — where the glucose readings are stored."""

MDC_ATTR_NUM_SEG: Final = 2385
"""Quantidade de segmentos no PM-Store."""

MDC_ATTR_SEG_USAGE_CNT: Final = 2427
"""Quantidade de entradas em um segmento."""

MDC_ATTR_TIME_ABS: Final = 2439
"""Meter clock (absolute date/time)."""

MDC_ATTR_ID_MODEL: Final = 2344
"""Modelo do aparelho."""

MDC_ATTR_ID_PROD_SPECN: Final = 2349
"""Production specification — lista com serial number, fw-revision etc."""

MDC_ATTR_ID_LABEL_STRING: Final = 2343
"""Object label (name)."""

MDC_CTXT_GLU_MEAL_FASTING: Final = 29268
"""Marcador de contexto "em jejum".

Fonte: nomenclatura ISO 11073-20601, citada no artigo do ``emogenet``.
Not observed in Active bytes — treat as unverified.
"""

# ---------------------------------------------------------------------------
# Result codes
# ---------------------------------------------------------------------------

CONFIG_REPORT_ID_EXTENDED_CONFIG_START: Final = 0x4000
"""``config-report-id`` meaning "start of extended configuration"."""

CONFIG_RESULT_ACCEPTED_CONFIG: Final = 0x0000
"""``config-result``: configuration accepted."""

ACCEPTED_UNKNOWN_CONFIG: Final = 0x0003
"""Association choice: we accept unknown configuration."""

DATA_PROTO_ID_11073: Final = 20601
"""``data-proto-id``: ISO/IEEE 11073-20601."""

PROTOCOL_VERSION_1: Final = 0x80000002
"""``protocolVersion``: 1, com o bit "prefers negotiation" ligado."""

ENCODING_RULES_MDER: Final = 0x8000
"""``encoding-rules``: MDER (Medical Device Encoding Rules)."""

NOMENCLATURE_VERSION: Final = 0x80000000
"""``nomenclatureVersion``."""

SYSTEM_TYPE_MANAGER: Final = 0x80000000
"""``systemType``: the PC is the association manager."""


# ---------------------------------------------------------------------------
# Codec — inteiros big-endian
# ---------------------------------------------------------------------------


def be16(data: bytes, offset: int = 0) -> int:
    """Read a ``uint16`` big-endian from ``data[offset:]``."""
    return struct.unpack_from(">H", data, offset)[0]


def be32(data: bytes, offset: int = 0) -> int:
    """Read a ``uint32`` big-endian from ``data[offset:]``."""
    return struct.unpack_from(">I", data, offset)[0]


def put16(value: int) -> bytes:
    """Codifica um ``uint16`` big-endian."""
    return struct.pack(">H", value)


def put32(value: int) -> bytes:
    """Codifica um ``uint32`` big-endian."""
    return struct.pack(">I", value)


def mdc_name(value: int) -> str:
    """Devolve o nome MDC correspondente a ``value`` (ou ``"0x%04X"``)."""
    return MDC_BY_VALUE.get(value, f"0x{value:04X}")


# ---------------------------------------------------------------------------
# APDU construction
# ---------------------------------------------------------------------------


def association_response() -> bytes:
    """Monta a "pairing confirmation" (``E3 00``) que o aparelho espera.

    44-byte payload, identical to what ``emogenet/accuchek`` sends:
    we accept unknown configuration, protocol 11073-20601, MDER encoding,
    and the PC declares itself as the association *manager*.
    """
    body = b"".join(
        (
            put16(ACCEPTED_UNKNOWN_CONFIG),
            put16(DATA_PROTO_ID_11073),
            put16(38),  # length of the protocol-information block
            put32(PROTOCOL_VERSION_1),
            put16(ENCODING_RULES_MDER),
            put32(NOMENCLATURE_VERSION),
            put32(0),  # functionalUnits: normal association
            put32(SYSTEM_TYPE_MANAGER),
            put16(8),  # tamanho do system-id
            put32(0x12345678),  # system-id high
            put32(0),
            put32(0),
            put32(0),
            put16(0),
        )
    )
    assert len(body) == 44, len(body)
    return put16(APDU_TYPE_ASSOCIATION_RESPONSE) + put16(len(body)) + body


def presentation(
    data_choice: int,
    payload: bytes,
    invoke_id: int,
) -> bytes:
    """Monta um APDU de dados (``E7 00``).

    Structure (ISO 11073-20601, MDER encoding)::

        E7 00 | LL LL | OO OO | II II | DD DD | payload…

        LL = comprimento total a partir do campo LL (= OO + 2)
        OO = comprimento da "octet string" (invoke-id + data-choice + payload)
        II = invoke-id
        DD = data-choice

    The ``LL`` field is always ``OO + 2`` — confirmed across the four APDU
    types measured in ``emogenet/accuchek`` (GET, ACTION, config ACK, segment
    ACK). Note that ``LL`` **does not** include the ``OO`` field itself, only
    the bytes after ``LL``.

    ``payload`` is the content that comes **after** the data-choice field.
    """
    inner = put16(invoke_id) + put16(data_choice) + payload
    return (
        put16(APDU_TYPE_PRESENTATION_APDU)
        + put16(len(inner) + 2)
        + put16(len(inner))
        + inner
    )


def get_request(handle: int = 0, invoke_id: int = 0) -> bytes:
    """Monta um GET de atributos (data-choice ``01 03``) do objeto ``handle``.

    The "data-append" of a GET is::

        [length-of-attribute-list(2)][handle(2)][current-time(4)][atributos…]

    O comprimento cobre tudo depois dele. Como pedimos a lista vazia, ele
    vale 6 (handle + current-time).
    """
    payload = put16(6) + put16(handle) + put32(0)
    return presentation(DATA_ADPU_INVOKE_GET, payload, invoke_id)


def action_request(
    handle: int,
    action: int,
    action_args: bytes = b"",
    invoke_id: int = 0,
) -> bytes:
    """Monta uma ACTION (data-choice ``01 07``).

    The "data-append" of an ACTION is::

        [length-of-action-argument-list(2)][handle(2)][action-type(2)][args…]

    O comprimento cobre handle + action-type + argumentos, ou seja
    ``4 + len(action_args)``.
    """
    payload = put16(4 + len(action_args)) + put16(handle) + put16(action) + action_args
    return presentation(DATA_ADPU_INVOKE_CONFIRMED_ACTION, payload, invoke_id)


#: Arguments for ``MDC_ACT_SEG_GET_INFO``: all segments.
#: Estrutura: [scope-length(2)][scope(2)][attr-length(2)][attr(2)]
ACTION_ARGS_SEG_GET_INFO: Final = put16(6) + put16(1) + put16(2) + put16(0)

#: Arguments for ``MDC_ACT_SEG_TRIG_XFER``: transfer segment 0.
#: Estrutura: [segment-length(2)][segment(2)]
ACTION_ARGS_SEG_TRIG_XFER: Final = put16(2) + put16(0)


def config_confirmation(invoke_id: int = 0) -> bytes:
    """Monta o ACK de configuraACK (``02 01`` + event ``0D 1C``).

    Content: ``config-report-id = 0x4000`` (start of extended configuration)
    and ``config-result = 0`` (configuration accepted).

    O "event report" tem a forma::

        [length-of-content(2)][handle(2)][time(4)][event-type(2)]
        [length-of-contents(2)][contents]

    com ``length-of-content`` = 10 + ``len(contents)``.
    """
    contents = put16(CONFIG_REPORT_ID_EXTENDED_CONFIG_START) + put16(
        CONFIG_RESULT_ACCEPTED_CONFIG
    )
    payload = (
        put16(10 + len(contents))  # length-of-content
        + put16(0)  # handle
        + put32(0)  # current time
        + put16(EVENT_TYPE_MDC_NOTI_CONFIG)
        + put16(len(contents))
        + contents
    )
    return presentation(DATA_ADPU_RESPONSE_CONFIRMED_EVENT_REPORT, payload, invoke_id)


def segment_ack(
    invoke_id: int,
    store_handle: int,
    u0: int,
    u1: int,
    u2: int,
) -> bytes:
    """Monta o ACK de um segmento de dados (``02 01`` + evento ``0D 21``).

    ``u0``/``u1``/``u2`` are the values read from the segment itself and
    must be echoed back to the meter.

    Estrutura (medida no ``emogenet/accuchek``)::

        [length-of-content(2)][handle(2)][time(4)][event-type(2)]
        [length-of-contents(2)][u0(4)][u1(4)][u2(2)][00 80(2)]

    The final flag ``00 80`` ("data received") lives **inside** the content
    (``length-of-contents`` = 12), e ``length-of-content`` = 22.
    """
    contents = put32(u0) + put32(u1) + put16(u2) + put16(0x0080)
    payload = (
        put16(10 + len(contents))  # length-of-content
        + put16(store_handle)
        + put32(0xFFFFFFFF)  # tempo relativo
        + put16(EVENT_TYPE_MDC_NOTI_SEGMENT_DATA)
        + put16(len(contents))
        + contents
    )
    return presentation(DATA_ADPU_RESPONSE_CONFIRMED_EVENT_REPORT, payload, invoke_id)





def release_request() -> bytes:
    """Build the association release request (``E4 00`` + ``00 00``)."""
    return put16(APDU_TYPE_ASSOCIATION_RELEASE_REQUEST) + put16(2) + put16(0)


def parse_apdu_header(data: bytes) -> tuple[int, int]:
    """Read ``(apdu_type, invoke_id)`` from the start of an APDU.

    For data APDUs (``E7 00``) the invoke-id fica no offset 6. Para os
    demais tipos nno invoke-id — ``0`` is returned.
    """
    if len(data) < 2:
        raise ValueError(f"APDU curto demais: {len(data)} byte(s)")
    apdu_type = be16(data, 0)
    if apdu_type == APDU_TYPE_PRESENTATION_APDU:
        if len(data) < 8:
            raise ValueError(f"APDU de dados curto demais: {len(data)} byte(s)")
        return apdu_type, be16(data, 6)
    return apdu_type, 0
