# Panel Part Verification

The words used when checking a panel's parts against its drawings.

## Language

**Outline device**:
A device the outline drawing names on its nameplate table or a printed callout, identified by its device tag.
_Avoid_: equipment, label

**BOM row**:
One numbered or unnumbered line of the actual BOM that lists a part with its quantity and part number.
_Avoid_: BOM item, entry

**Not in BOM**:
An outline device whose tag no BOM row lists.
_Avoid_: missing part, unlinked

**Model conflict**:
A device tag that the material list and the BOM both list, with different manufacturer models.
_Avoid_: Not in BOM, difference
