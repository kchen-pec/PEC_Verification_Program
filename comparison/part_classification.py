"""Describe a part's electrical and mechanical role without approving evidence."""

import re

PART_TYPES = ("Electrical", "Mechanical", "Both", "Review")
CLASSIFICATION_VERSION = 1


def _description_type(description):
    text = re.sub(r"\s+", " ", (description or "").upper()).strip()
    # Accessory identity comes before the equipment it is made for.
    mechanical = (
        r"\b(?:MOUNTING|ADAPTER|LEGEND|NAME)\s*PLATE\b",
        r"\bMOUNTING BRACKET\b",
        r"\bMOUNTING BASE\b",
        r"\b(?:DIN RAIL )?MOUNT(?:ING)? ADAPTER\b",
        r"\bNAMEPLATE\b",
        r"\bCONTACT BLOCK HOLDER\b",
        r"\bCONTACT POSITION HOLDER\b",
        r"\bMECHANICAL LATCHING UNIT\b",
    )
    for pattern in mechanical:
        if re.search(pattern, text) and not re.search(
            r"\b(?:CONTROL|TRIP|STOP)\b.*\bSWITCH\b", text
        ):
            return (
                "Mechanical",
                "Mounting hardware, label or mechanical accessory",
            )
    # A relay description may mention a motor/counter that it controls.
    electrical_component = r"\b(?:RELAY|CONTACTOR|FUSE|BULB|COIL|SOCKET|THERMOSTAT|HEATER|HEATING|RESISTOR|CAPACITOR|DIODE|TERMINAL BLOCK|CONTACT BLOCK|AUXILIARY CONTACTS?|INPUT MODULE|COMMUNICATIONS MODULE|POWER SUPPLY UNIT)\b"
    if re.search(electrical_component, text):
        return "Electrical", "Electrical circuit component"
    both = r"\b(?:PILOT LIGHT|CONTROL SWITCH|COUNTER|MOTOR|ACTUATOR|SOLENOID|CIRCUIT BREAKER|ANNUNCIATOR|DISPLAY|HMI|EMERGENCY STOP|DOOR OPERATED|DOOR-OPERATED)\b"
    if re.search(both, text):
        return (
            "Both",
            "Electrical device with an operator, actuator or panel mounting interface",
        )
    hardware = r"\b(?:BRACKETS?|PLATES?|FASTENERS?|BOLTS?|NUTS?|SCREWS?|WASHERS?|SPACERS?|STANDOFFS?|GASKETS?|HINGES?|LATCHES?|HANDLES?|KNOBS?|ESCUTCHEONS?|ENCLOSURES?|FRAMES?|DOORS?|PANELS?)\b"
    electrical = r"\b(?:LED|LIGHT|OUTLET|GFR|TRANSFORMER|SWITCH|CONTACTS?|CABLE|WIRE|WIRING|POWER SUPPLY|BUS(?:\s*BAR)?)\b"
    has_mechanical, has_electrical = bool(re.search(hardware, text)), bool(
        re.search(electrical, text)
    )
    if has_mechanical and has_electrical:
        return (
            "Both",
            "Description explicitly includes electrical and mechanical functions",
        )
    if has_mechanical:
        return "Mechanical", "Structural or mounting hardware"
    if has_electrical:
        return "Electrical", "Electrical circuit or connection component"
    return "Review", "Description does not establish the part's role"


def classify_part(material, bom=None):
    """Use component descriptions, never a device code or parent section title."""
    evidence = []
    for source, row in (("Material list", material), ("Actual BOM", bom or {})):
        description = row.get("description", "")
        if description:
            category, reason = _description_type(description)
            evidence.append(
                {
                    "source": source,
                    "description": description,
                    "category": category,
                    "reason": reason,
                }
            )
    categories = {e["category"] for e in evidence} - {"Review"}
    if "Mechanical" in categories and categories.intersection(
        {"Electrical", "Both"}
    ):
        category, reason = (
            "Review",
            "Material-list and BOM descriptions disagree on the part's role",
        )
    elif material.get("confidence", 1) < 0.75:
        category, reason = (
            "Review",
            "Low OCR confidence; check the component description",
        )
    elif categories:
        category = "Both" if "Both" in categories else next(iter(categories))
        reason = next(
            e["reason"] for e in evidence if e["category"] == category
        )
    else:
        category, reason = (
            "Review",
            "No clear component description; review the source documents",
        )
    return {
        "category": category,
        "reason": reason,
        "method": "Description rules",
        "verified": False,
        "version": CLASSIFICATION_VERSION,
        "evidence": evidence,
    }


def classify_nameplate(plate):
    text = plate.get("text", "")
    if re.match(
        r"\s*(VERIFY|WARNING|CAUTION|DANGER)\b", text, re.I
    ) or re.search(r"INFORMATION TAG|MESSAGE INDICATION", text, re.I):
        return {
            "category": "Mechanical",
            "reason": "Printed nameplate or instruction label",
            "method": "Description rules",
            "verified": False,
            "version": CLASSIFICATION_VERSION,
            "evidence": [{"source": "Nameplate legend", "description": text}],
        }
    return classify_part({"description": text})


def ensure_tree_classifications(tree):
    """Fill older trees without replacing reviewed classifications."""
    for node in tree["nodes"]:
        for candidate in node["candidates"]:
            candidate.setdefault(
                "classification",
                classify_part(candidate["material"], candidate.get("bom")),
            )
        node.setdefault(
            "classification",
            node["candidates"][0]["classification"]
            if node.get("kind") == "device_part"
            else classify_nameplate(node["nameplate"]),
        )


def set_part_classification(tree, node, candidate, category, note):
    """Review the selected material row's role without changing its part links."""
    if category not in PART_TYPES or not note.strip():
        raise ValueError("Choose a part type and enter a review note")
    if node not in tree["nodes"] or candidate not in node["candidates"]:
        raise ValueError("Select a material/BOM part row")
    index = candidate["result_index"]
    reviewed = {
        "category": category,
        "reason": note.strip(),
        "method": "Manual review",
        "verified": True,
        "version": CLASSIFICATION_VERSION,
        "evidence": candidate.get("classification", {}).get("evidence", []),
        "previous": dict(candidate.get("classification", {})),
    }
    for other in tree["nodes"]:
        for row in other["candidates"]:
            if row["result_index"] == index:
                row["classification"] = dict(reviewed)
                if other.get("kind") == "device_part":
                    other["classification"] = dict(reviewed)
