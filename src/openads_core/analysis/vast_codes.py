"""IAB VAST error codes (VAST 2.0–4.3) with the usual cause and fix, in ad-ops language.

Source: IAB Tech Lab VAST 4.3, section "VAST Error Codes". Codes outside the IAB range (for
example SpringServe's own 1xxx codes) are reported as platform-specific.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class VastCode:
    code: str
    meaning: str
    usual_cause: str
    fix: str


_CODES = [
    VastCode(
        "100",
        "XML parsing error",
        "Malformed VAST from the demand source.",
        "Validate the tag's XML; ask the partner for a fixed endpoint.",
    ),
    VastCode(
        "101",
        "VAST schema validation error",
        "Required elements missing or misplaced.",
        "Run the tag through a VAST validator and send the partner the failing element.",
    ),
    VastCode(
        "102",
        "VAST version not supported",
        "Player cannot read that VAST version.",
        "Ask for VAST 3/4 or upgrade the player SDK.",
    ),
    VastCode(
        "200",
        "Trafficking error",
        "Ad type not what the player expected.",
        "Check linear vs non-linear and the requested ad type.",
    ),
    VastCode(
        "201",
        "Unexpected linearity",
        "Non-linear ad returned for a linear slot.",
        "Restrict the demand tag to linear video.",
    ),
    VastCode(
        "202",
        "Unexpected duration",
        "Creative longer than the slot or pod allows.",
        "Pass max duration in the request; enforce duration targeting on the tag.",
    ),
    VastCode(
        "203",
        "Unexpected size",
        "Creative dimensions the player cannot use.",
        "Pass player size; ask for multiple renditions.",
    ),
    VastCode(
        "204",
        "Ad category required",
        "Category missing where the publisher requires one.",
        "Ask the buyer to send IAB categories.",
    ),
    VastCode(
        "205",
        "Ad category blocked",
        "Category on the publisher's block list.",
        "Expected behaviour; review blocks if fill matters more.",
    ),
    VastCode(
        "206",
        "Ad break shortened",
        "Ad not served because the break was cut.",
        "Check pod duration and the player's break logic.",
    ),
    VastCode(
        "300",
        "General wrapper error",
        "A wrapper hop failed.",
        "Follow the wrapper chain hop by hop to find the failing partner.",
    ),
    VastCode(
        "301",
        "Timeout of VAST URI in a wrapper",
        "A wrapper hop was too slow.",
        "Shorten the chain or raise the timeout for that partner; check their latency.",
    ),
    VastCode(
        "302",
        "Wrapper limit reached",
        "Too many redirects.",
        "Cap wrapper depth with the partner; prefer direct inline sources.",
    ),
    VastCode(
        "303",
        "No ads VAST response after one or more wrappers",
        "The chain ended empty (no fill at the end, often a changed or broken endpoint).",
        "Check recent changes to the endpoint URL and macros; test the tag with real params.",
    ),
    VastCode(
        "304",
        "Inline response failed to load in time",
        "The final inline was too slow.",
        "Raise the timeout or ask the partner to cache responses.",
    ),
    VastCode(
        "400",
        "General linear error",
        "Player could not show the linear ad.",
        "Check media types and player logs.",
    ),
    VastCode(
        "401",
        "File not found",
        "Media file URL is dead.",
        "Ask the partner to fix the creative; block it if it repeats.",
    ),
    VastCode(
        "402",
        "Timeout of media file URI",
        "Media file too slow to load (often heavy files on CTV).",
        "Ask for lower bitrates / CDN-hosted files; check the device's network.",
    ),
    VastCode(
        "403",
        "No supported media file",
        "No MIME type or bitrate the player can play.",
        "Ask for MP4/HLS renditions the device supports; on CTV ask for mezzanine + MP4.",
    ),
    VastCode(
        "405",
        "Problem displaying media file",
        "File loaded but failed to play.",
        "Test the creative on the target device; check codecs.",
    ),
    VastCode(
        "406",
        "Mezzanine file required",
        "SSAI needs a mezzanine file that is missing.",
        "Ask the buyer to include a Mezzanine element.",
    ),
    VastCode(
        "407",
        "Mezzanine still downloading",
        "First impression of a new creative under SSAI.",
        "Usually clears once transcoding finishes.",
    ),
    VastCode(
        "408",
        "Conditional ad rejected",
        "VPAID/conditional ad not allowed.",
        "Block VPAID on CTV / SSAI tags.",
    ),
    VastCode(
        "409",
        "Interactive unit not executed",
        "SIMID/VPAID could not run.",
        "Turn off interactive units for this inventory.",
    ),
    VastCode(
        "410",
        "Verification unit not executed",
        "OMID verification script could not run.",
        "Check verification vendor support on the device.",
    ),
    VastCode(
        "411",
        "Mezzanine not as expected",
        "Mezzanine file has the wrong spec.",
        "Send the partner the transcoder's requirements.",
    ),
    VastCode("500", "General non-linear error", "Non-linear ad failed.", "Check player logs."),
    VastCode(
        "501",
        "Non-linear dimensions too big",
        "Overlay larger than the player.",
        "Pass player size; restrict sizes.",
    ),
    VastCode(
        "502",
        "Unable to fetch non-linear resource",
        "Overlay asset unreachable.",
        "Ask the partner to fix the asset URL.",
    ),
    VastCode(
        "503",
        "No supported non-linear resource",
        "Unsupported overlay type.",
        "Restrict to supported types.",
    ),
    VastCode("600", "General companion error", "Companion failed.", "Check companion sizes."),
    VastCode(
        "601",
        "Companion dimensions do not fit",
        "No slot for that size.",
        "Map companion sizes to page slots.",
    ),
    VastCode(
        "602",
        "Required companion not displayed",
        "Missing slot for a required companion.",
        "Add the slot or exclude the line.",
    ),
    VastCode(
        "603",
        "Unable to fetch companion",
        "Companion asset unreachable.",
        "Ask the partner to fix it.",
    ),
    VastCode(
        "604", "No supported companion type", "Unsupported companion resource.", "Restrict types."
    ),
    VastCode(
        "900",
        "Undefined error",
        "Player could not classify the failure.",
        "Reproduce with the tag inspector and player logs.",
    ),
    VastCode("901", "General VPAID error", "VPAID creative failed.", "Block VPAID where possible."),
    VastCode(
        "902",
        "General interactive creative error",
        "SIMID creative failed.",
        "Turn off interactive units for this inventory.",
    ),
]

VAST_CODES: dict[str, VastCode] = {c.code: c for c in _CODES}


def explain(code: str | int) -> VastCode:
    key = str(code).strip()
    if key in VAST_CODES:
        return VAST_CODES[key]
    if key.isdigit() and len(key) == 3 and key[0] + "00" in VAST_CODES:
        base = VAST_CODES[key[0] + "00"]
        return VastCode(key, f"{base.meaning} (sub-code)", base.usual_cause, base.fix)
    return VastCode(
        key,
        "Platform-specific code (not an IAB VAST code)",
        "Defined by the ad server, not the VAST spec.",
        "Look the code up in the platform's error-code reference.",
    )
