"""Small multiset comparison for one manually selected detail and part."""

from collections import Counter
from decimal import Decimal, InvalidOperation
from copy import deepcopy
from fractions import Fraction
import re
import math

from parsing.pdf_dimensions import NUMBER, numeric

UNIT_ALIASES = {
    'in': 'inch',
    'in.': 'inch',
    'inch': 'inch',
    'inches': 'inch',
    '"': 'inch',
    'mm': 'mm',
    'millimeter': 'mm',
    'millimeters': 'mm',
    'millimetre': 'mm',
    'millimetres': 'mm',
    'cm': 'cm',
    'degree': 'degree',
}


def _unit(unit):
    return (
        UNIT_ALIASES.get(str(unit).strip().lower(), unit)
        if unit is not None
        else None
    )


def measurement_key(item):
    if item.get('value') is None or isinstance(item.get('value'), bool):
        raise ValueError('measurement value is missing')
    try:
        value, unit = Decimal(str(item['value'])), _unit(item.get('unit'))
    except InvalidOperation as exc:
        raise ValueError('measurement is not numeric') from exc
    if not value.is_finite() or value < 0:
        raise ValueError('measurement is not finite')
    factors = {'inch': '25.4', 'in': '25.4', 'mm': '1', 'cm': '10'}
    if unit not in {None, 'inch', 'mm', 'cm', 'degree'}:
        raise ValueError('unsupported measurement unit')
    if unit is not None and (item['category'] == 'angle') != (unit == 'degree'):
        raise ValueError('incompatible measurement category and unit')
    if unit in factors:
        value, unit = value * Decimal(factors[unit]), 'mm'
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError('measurement exceeds supported numeric range')
    category = item['category']
    if item.get('_comparison_feature'):
        category += ':' + item['_comparison_feature']
    return (category, numeric, unit)


# Default fit band when the part drawing prints no tolerance: +/-0.01 in.
FIT_TOLERANCE_MM = 0.254
OUTSIDE_FIT = ':outside_fit'
_NON_MOUNTING = re.compile(r'\b(?:OVERALL|BODY|DEPTH|BEZEL|HOUSING|THICKNESS)\b', re.I)
_MOUNTING = re.compile(r'CUT[- ]?OUT|HOLE|MOUNT|DRILL|PANEL', re.I)


def non_mounting_feature(item):
    """Overall/body/bezel sizes describe the part, not the panel opening."""
    feature = str(item.get('feature') or '')
    return bool(_NON_MOUNTING.search(feature)) and not _MOUNTING.search(feature)


def _to_mm(value, unit):
    factor = {'inch': 25.4, 'mm': 1.0, 'cm': 10.0}.get(_unit(unit))
    if factor is None or isinstance(value, bool):
        return None
    return float(value) * factor


def panel_actual_mm(item):
    """Panel size in mm from the printed callout: the shop cuts to the label
    (∅0.88"), not to a drafting circle drawn at 0.875"."""
    return _to_mm(item['value'], item.get('unit'))


def _tolerance_number(value):
    """A printed tolerance as a number; exact strings such as '1/1000' count."""
    if isinstance(value, str):
        try:
            return float(Fraction(value.strip()))
        except (ValueError, ZeroDivisionError, OverflowError):
            return None
    return value


def part_range_mm(item):
    """Allowed panel size in mm: printed tolerance, MIN, or the default band."""
    nominal = _to_mm(item['value'], item.get('unit'))
    if nominal is None:
        return None
    tolerance = item.get('tolerance') or {}
    if tolerance.get('unresolved'):
        return None  # The lost symbol may be a minus sign; never assume a band.
    plus, minus = tolerance.get('plus'), tolerance.get('minus')
    if isinstance(plus, str) or isinstance(minus, str):
        plus, minus = _tolerance_number(plus), _tolerance_number(minus)
        if plus is None or minus is None:
            return None  # A printed tolerance that cannot be read is unknown.
    if isinstance(plus, (int, float)) and isinstance(minus, (int, float)):
        unit = tolerance.get('unit') or item.get('unit')
        plus, minus = _to_mm(plus, unit), _to_mm(minus, unit)
        if plus is not None and minus is not None:
            return nominal - abs(minus), nominal + abs(plus)
    text = str(item.get('display_value') or item.get('text') or '')
    if re.search(r'\bMIN\b', text, re.I):
        return nominal, nominal + FIT_TOLERANCE_MM
    if re.search(r'\bMAX\b', text, re.I):
        return nominal - FIT_TOLERANCE_MM, nominal
    return nominal - FIT_TOLERANCE_MM, nominal + FIT_TOLERANCE_MM


def mark_stacked_minus_zero(items, pool=None):
    """Read 'Ø22.3' with a lone '0' just right of it as a stacked +x/-0 tolerance.

    PDF text often splits a stacked tolerance into separate items and drops
    the '+x' line; the remaining lower '0' still means the size is a minimum.
    ``pool`` holds every reading of the part, so a value moved to another
    list still finds its tolerance on the page.
    """

    def box(item):
        source = item.get('source') or {}
        bbox = source.get('bbox')
        if isinstance(bbox, dict):
            bbox = [bbox.get(k) for k in ('x0', 'y0', 'x1', 'y1')]
        if (
            isinstance(bbox, (list, tuple)) and len(bbox) == 4
            and all(isinstance(v, (int, float)) for v in bbox)
        ):
            return source.get('page'), bbox
        return None

    zeros = [
        box(item)
        for item in (pool if pool is not None else items)
        if item.get('value') == 0
        and str(item.get('display_value', '')).strip() == '0'
        and box(item)
    ]

    def stacked(item):
        located = box(item)
        if not located or not item.get('value') or item.get('tolerance'):
            return False
        page, (x0, y0, x1, y1) = located
        height = max(y1 - y0, 1e-6)
        return any(
            zero_page == page
            and 0 <= zx0 - x1 <= 1.5 * height
            and zy0 < y1 and zy1 > y0  # same line
            and zy0 > y0               # lower half: the minus line
            for zero_page, (zx0, zy0, zx1, zy1) in zeros
        )

    return [
        dict(
            item,
            tolerance=dict(plus=FIT_TOLERANCE_MM, minus=0, unit='mm'),
            tolerance_inferred='stacked minus-zero',
        )
        if stacked(item)
        else item
        for item in items
    ]


def part_fits_panel(part_item, panel_item):
    """Same kind of feature, and the panel size lies within the part's range."""
    if part_item.get('category') != panel_item.get('category'):
        return False
    actual, allowed = panel_actual_mm(panel_item), part_range_mm(part_item)
    if actual is None or allowed is None:
        return False
    return allowed[0] - 1e-6 <= actual <= allowed[1] + 1e-6


def _fit_to_panel(panel_items, part_items, counter, *, repeated_callouts):
    """Re-key each part value onto the panel value it fits; others never match.

    Counter keys stay exact, so a part value that only coincides with a panel
    key after rounding (but is outside the allowed range) is moved aside.
    """
    targets, needed = {}, Counter()
    for item in panel_items:
        try:
            key = measurement_key(item)
        except (KeyError, TypeError, ValueError):
            continue
        if key[2] != 'mm':
            continue
        targets[key] = item
        try:
            needed[key] += _quantity(item.get('quantity', 1))
        except ValueError:
            pass
    fitted = Counter(counter)
    supply = []  # [part key, units not yet placed, {panel key it fits: distance}]
    for item in part_items:
        try:
            key = measurement_key(item)
            amount = _quantity(item.get('quantity', 1))
        except (KeyError, TypeError, ValueError):
            continue
        if key[2] != 'mm' or fitted[key] < amount:
            continue
        fits = {
            target: abs(panel_actual_mm(panel) - key[1])
            for target, panel in targets.items()
            if target[0] == key[0] and part_fits_panel(item, panel)
        }
        fitted[key] -= amount
        supply.append([key, amount, fits, part_range_mm(item)])
    # Fill each panel size's quantity before any size takes spares. Smallest size
    # first, tightest upper limit first, places the most holes when bands overlap.
    for target in sorted(needed, key=lambda key: (key[0], key[1])):
        for entry in sorted(
            (
                e for e in supply
                if target in e[2]
                # A PDF may print one length twice, so two readings must not
                # cover two panel sizes. Hole counts are checked separately.
                and not (repeated_callouts and not e[0][0].startswith('diameter'))
            ),
            key=lambda e: (e[3][1], e[2][target]),
        ):
            taken = min(entry[1], needed[target])
            entry[1] -= taken
            needed[target] -= taken
            fitted[target] += taken
    for key, amount, fits, _ in supply:
        if not amount:
            continue
        if fits:
            key = min(fits, key=lambda target: (fits[target], target))
        elif key in targets:
            # Equal after rounding but outside the allowed range: not a match.
            key = (key[0] + OUTSIDE_FIT,) + key[1:]
        fitted[key] += amount
    return +fitted


def _quantity(value):
    try:
        quantity = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError('invalid quantity') from exc
    if (
        isinstance(value, bool)
        or not quantity.is_finite()
        or quantity < 1
        or quantity != quantity.to_integral_value()
    ):
        raise ValueError('quantity must be a positive integer')
    return int(quantity)


def thread_key(item):
    thread = item.get('thread')
    if not isinstance(thread, str) or not thread.strip():
        raise ValueError('thread specification is missing')
    return (''.join(thread.upper().split()), _quantity(item['quantity']))


def _thread_counter(items):
    counter, invalid = Counter(), []
    for item in items:
        try:
            counter[thread_key(item)] += 1
        except (KeyError, TypeError, ValueError):
            invalid.append(item)
    return counter, invalid


def _difference(left, right, source_items=(), evidence_items=()):
    """Compare canonical keys but display the original drawing's values/units."""
    difference = left - right
    if not difference:
        return []
    sources, evidence = {}, {}
    for item in source_items:
        try:
            sources.setdefault(measurement_key(item), item)
        except (ValueError, TypeError, KeyError):
            continue
    for item in evidence_items:
        try:
            key = (
                thread_key(item) if 'thread' in item else measurement_key(item)
            )
            evidence.setdefault(key, []).append(item)
        except (ValueError, TypeError, KeyError):
            continue
    rows = []
    for key, count in sorted(difference.items(), key=lambda pair: str(pair[0])):
        row = {'key': list(key), 'count': count}
        base = (
            (key[0][: -len(OUTSIDE_FIT)],) + tuple(key[1:])
            if str(key[0]).endswith(OUTSIDE_FIT)
            else key
        )
        item = sources.get(base)
        if item is not None:
            row['display_key'] = [
                item['category'],
                item['value'],
                item.get('unit'),
            ]
            row['display_value'] = item.get('display_value')
            if item.get('_comparison_feature'):
                row['feature'] = item['_comparison_feature']
        if key in evidence:
            row['candidates'] = evidence[key][:count]
        rows.append(row)
    return rows


def _measurement_counter(items):
    counter = Counter()
    invalid = []
    seen = set()
    for item in items:
        try:
            source = item.get('source', {})
            identifier = (
                ('candidate', source.get('sha256'), item['id'])
                if item.get('id')
                else (
                    'entity',
                    source.get('type'),
                    source.get('layout'),
                    source['handle'],
                )
                if source.get('handle')
                else None
            )
            if identifier is not None and identifier in seen:
                raise ValueError('duplicate measurement evidence')
            if identifier is not None:
                seen.add(identifier)
            counter[measurement_key(item)] += _quantity(item.get('quantity', 1))
        except (KeyError, TypeError, ValueError):
            invalid.append(item)
    return counter, invalid


def _hole_counts_differ(panel_holes, part_holes, *, repeated_callouts):
    """True when holes that fit each other do not add up to the same count.

    Sizes that share a fitting part value are counted together. PDF drawings
    repeat one callout (inch and mm, two views), so with ``repeated_callouts``
    the part's count is its largest callout; CAD lists each hole separately.
    """
    # shortcut: two separate same-size patterns in one PDF are not added up;
    # tell them apart by position if that ever shows up.
    total = max if repeated_callouts else sum

    def valid(items):
        rows = []
        for item in items:
            try:
                measurement_key(item)
                rows.append((item, _quantity(item.get('quantity', 1))))
            except (KeyError, TypeError, ValueError):
                continue
        return rows

    offered = valid(part_holes)
    groups = []  # (indexes into offered, panel count)
    for hole, count in valid(panel_holes):
        fits = {
            i
            for i, (item, _) in enumerate(offered)
            if part_fits_panel(item, hole)
        }
        if not fits:
            continue  # A missing size is reported by the comparison itself.
        for group in [g for g in groups if g[0] & fits]:
            groups.remove(group)
            fits |= group[0]
            count += group[1]
        groups.append((fits, count))
    return any(total(offered[i][1] for i in fits) != count for fits, count in groups)


def _lengths_repeated(panel_items, part_items, matched):
    """True when equal panel lengths are matched only by adding PDF readings.

    A PDF may print one length twice, so two 45 mm readings do not prove a
    45 x 45 cutout. A single reading with the full quantity does ("45 SQ", or
    a quantity set in the PDF review).
    """
    for panel_item in panel_items:
        try:
            key = measurement_key(panel_item)
        except (KeyError, TypeError, ValueError):
            continue
        if panel_item['category'] != 'linear' or matched[key] < 2:
            continue
        largest = 0
        for item in part_items:
            try:
                if part_fits_panel(item, panel_item) or measurement_key(item) == key:
                    largest = max(largest, _quantity(item.get('quantity', 1)))
            except (KeyError, TypeError, ValueError):
                continue
        if largest < matched[key]:
            return True
    return False


def _unidentified_size(item):
    """An unreviewed PDF size that the reader could not tie to a cutout."""
    return (
        item.get('source', {}).get('type') == 'PDF'
        and not item.get('verified')
        and not item.get('feature')
    )


def clean_match(result):
    """Met, with no panel size left over. Use this to call a detail matched;
    requirements_satisfied alone also covers results that still need review."""
    return bool(
        result.get('requirements_satisfied')
        and not result.get('uncompared_sizes')
    )


def compare_detail_to_part(
    panel,
    part,
    detail_name,
    *,
    comparison_mode='verified',
    comparison_scope='all',
):
    if comparison_mode not in {'verified', 'displayed_values'}:
        raise ValueError('Unknown comparison mode')

    def accepted_annotation(item):
        return (
            comparison_mode == 'displayed_values'
            and item.get('source', {}).get('extraction')
            == 'displayed_annotation'
        )

    if part.get('purpose') != 'part_measurements' or not part.get(
        'part_number'
    ):
        raise ValueError('Second input must be JSON created by part-extract')
    try:
        detail = panel['details'][detail_name]
    except KeyError as exc:
        raise ValueError(f'Panel detail not found: {detail_name}') from exc
    from comparison.bom_measurement_checks import with_twin_units
    from comparison.compatibility_scope import cutout_requirement, unknown_items

    part = with_twin_units(part)  # before scoping can drop a twin
    panel_detail = detail  # before any scope narrows it
    whole_part = part
    layout_requirements = []
    if comparison_scope == 'cutout_diameter':
        from comparison.compatibility_scope import scope_compatibility

        detail, part, layout_requirements = scope_compatibility(detail, part)
    elif comparison_scope != 'all':
        raise ValueError('Unknown comparison scope')

    def is_cutout(item):
        return cutout_requirement(item)

    cutout_items = [
        item for item in detail.get('measurements', []) if is_cutout(item)
    ]
    context_requirements = {}
    if cutout_items and comparison_scope == 'all':
        original = detail
        detail = deepcopy(detail)
        detail['measurements'] = cutout_items
        handles = {
            item.get('source', {}).get('handle') for item in cutout_items
        }
        # Thread and hole callouts stay in scope: holes beside a cutout
        # still have to be found on the part.
        for section in (
            'unresolved_dimensions',
            'invalid_measurements',
            'unverified_measurements',
        ):
            detail[section] = [
                item
                for item in original.get(section, [])
                if is_cutout(item)
                or item.get('category') == 'detail_selection'
                or (
                    item.get('source', {}).get('handle') is not None
                    and item['source']['handle'] in handles
                )
            ]
            context_requirements[section] = [
                item
                for item in original.get(section, [])
                if item not in detail[section]
            ]
        context_requirements['measurements'] = [
            item
            for item in original.get('measurements', [])
            if not is_cutout(item)
        ]
    panel_measurements, invalid_panel = _measurement_counter(
        detail.get('measurements', [])
    )
    part_items = part.get('measurements', [])
    if (
        cutout_items
        and comparison_scope == 'all'
        and any(is_cutout(item) for item in part_items)
    ):
        part_items = [
            item for item in part_items
            if is_cutout(item) or item.get('category') == 'diameter'
        ]
    readings = [
        *part.get('measurements', []),
        *part.get('unresolved_dimensions', []),
    ]
    part_items = [
        item
        for item in mark_stacked_minus_zero(part_items, readings)
        if not non_mounting_feature(item)
    ]
    part_measurements, invalid_part = _measurement_counter(part_items)
    is_pdf = part.get('source', {}).get('format') == 'PDF'
    part_measurements = _fit_to_panel(
        detail.get('measurements', []),
        part_items,
        part_measurements,
        repeated_callouts=is_pdf,
    )
    comparison_part_measurements = part_measurements.copy()
    consumed_cutout_lines = Counter()
    # A reviewed PDF cutout callout may omit the diameter glyph from extracted
    # text while the drawing itself shows it. If the reviewer explicitly
    # checked the source and assigned the feature to the cutout, allow that
    # exact numeric callout to satisfy a diameter requirement. Keep this narrow
    # and auditable; unreviewed or unassigned linear dimensions stay linear.
    review_decisions = part.get('review_decisions', {})
    if is_pdf and isinstance(review_decisions, dict):
        cutout_lines = Counter()
        for item in part_items:
            decision = review_decisions.get(item.get('id'), {})
            if (
                item.get('category') != 'linear'
                or not item.get('verified')
                or str(item.get('feature', '')).strip().casefold() != 'cutout'
                or decision.get('source_verified') is not True
            ):
                continue
            try:
                cutout_lines[measurement_key(item)] += _quantity(
                    item.get('quantity', 1)
                )
            except (KeyError, TypeError, ValueError):
                continue
        for item in detail.get('measurements', []):
            if item.get('category') != 'diameter':
                continue
            try:
                diameter_key = measurement_key(item)
            except (KeyError, TypeError, ValueError):
                continue
            linear_key = ('linear', diameter_key[1], diameter_key[2])
            available = max(
                0,
                cutout_lines[linear_key]
                - min(cutout_lines[linear_key], panel_measurements[linear_key]),
            )
            count = min(
                available,
                max(
                    0,
                    panel_measurements[diameter_key]
                    - comparison_part_measurements[diameter_key],
                ),
            )
            if count:
                comparison_part_measurements[diameter_key] += count
                consumed_cutout_lines[linear_key] += count
    panel_threads, invalid_panel_threads = _thread_counter(
        detail.get('thread_callouts', [])
    )
    part_threads, invalid_part_threads = _thread_counter(
        part.get('thread_callouts', [])
    )
    missing_measurements = panel_measurements - comparison_part_measurements
    missing_threads = panel_threads - part_threads
    # Datasheets often draw one hole of a pattern without printing a count:
    # a short hole count is then unconfirmed, not a definite mismatch.
    uncounted_pattern = False
    for item in detail.get('measurements', []):
        try:
            key = measurement_key(item)
        except (KeyError, TypeError, ValueError):
            continue
        if not key[0].startswith('diameter') or not missing_measurements[key]:
            continue
        fitting = [p for p in part_items if part_fits_panel(p, item)]
        # One PDF callout with no count; CAD parts list every hole separately.
        if is_pdf and len(fitting) == 1 and not fitting[0].get('explicit_quantity'):
            uncounted_pattern = True
    matched_measurements = panel_measurements & comparison_part_measurements
    matched_threads = panel_threads & part_threads
    measurements_match = not missing_measurements
    threads_match = not missing_threads
    pending_measurements, pending_threads = Counter(), Counter()
    numeric_candidates, thread_candidates = [], []
    glyph_leads_used = False
    pdf_candidates = part.get('unresolved_dimensions', []) if is_pdf else []
    if pdf_candidates:
        # Possible matches remain unapproved, in their own report section.
        numeric_candidates = [
            c
            for c in pdf_candidates
            if c.get('value') is not None
            and not c.get('bare_integer')
            and not c.get('parse_incomplete')
            and _unit(c.get('unit')) in {'inch', 'mm', 'cm', 'degree'}
        ]
        numeric_candidates = [
            c
            for c in mark_stacked_minus_zero(numeric_candidates, readings)
            if not non_mounting_feature(c)
        ]
        # Scans often lose the diameter glyph; such a length is only ever
        # offered as a pending hole lead here, never as a match.
        def pending_for(candidates):
            return missing_measurements & _fit_to_panel(
                detail.get('measurements', []),
                candidates,
                _measurement_counter(candidates)[0],
                repeated_callouts=is_pdf,
            )

        without_leads = pending_for(numeric_candidates)
        numeric_candidates += [
            dict(
                c,
                category='diameter',
                diameter_symbol_missing=True,
                **({'id': f"{c['id']}:diameter"} if c.get('id') else {}),
            )
            for c in numeric_candidates
            if c.get('category') == 'linear'
        ]
        pending_measurements = pending_for(numeric_candidates)
        glyph_leads_used = pending_measurements != without_leads
        candidate_threads = Counter()
        for candidate in pdf_candidates:
            if candidate.get('category') == 'thread':
                try:
                    candidate_threads[thread_key(candidate)] += 1
                    thread_candidates.append(candidate)
                except (ValueError, TypeError, KeyError):
                    continue
        pending_threads = missing_threads & candidate_threads
    review_reasons = []
    if invalid_panel_threads:
        review_reasons.append('panel detail has invalid thread callouts')
    if missing_threads and invalid_part_threads:
        review_reasons.append(
            'part has invalid thread callouts that may satisfy missing requirements'
        )
    measured_handles = {
        item.get('source', {}).get('handle')
        for item in detail.get('measurements', [])
        if item.get('source', {}).get('handle') is not None
    }
    unchecked_callouts = any(
        item.get('source', {}).get('handle') not in measured_handles
        for item in detail.get('hole_callouts', [])
    )
    if unchecked_callouts:
        review_reasons.append('hole callouts require feature comparison')
    if (
        not detail.get('measurements')
        and not detail.get('hole_callouts')
        and not detail.get('thread_callouts')
    ):
        review_reasons.append('panel detail contains no extracted requirements')
    if detail.get('unresolved_dimensions'):
        review_reasons.append('panel detail has unresolved dimensions')
    if detail.get('invalid_measurements'):
        review_reasons.append(
            'panel detail has suspicious or invalid measurements'
        )
    unverified = [
        item
        for item in detail.get('unverified_measurements', [])
        if not accepted_annotation(item)
    ]
    if unverified:
        review_reasons.append('panel detail has unverified measurements')

    # Panel dimensions that never reach the comparison: a PASS would hide them.
    def not_compared(source):
        return [
            *source.get('invalid_measurements', []),
            *(
                item
                for item in source.get('unresolved_dimensions', [])
                if item.get('category') != 'detail_selection'
            ),
            *(
                item
                for item in source.get('unverified_measurements', [])
                if not accepted_annotation(item)
            ),
        ]

    # Scoping to a cutout drops the rest, but holes beside it still count.
    unread_dimensions = bool(not_compared(detail)) or any(
        item.get('category') == 'diameter'
        or re.search(r'[\u00d8\u2205\u2300]|%%c', str(item.get('display_value')), re.I)
        for item in not_compared(panel_detail)
    )
    if unread_dimensions:
        review_reasons.append(
            'panel dimensions that could not be read were not compared'
        )
    unknown = unknown_items(panel_detail)
    if unknown:
        review_reasons.append(
            'panel items of an unknown kind were not compared: '
            + ', '.join(unknown)
        )
    if invalid_panel:
        review_reasons.append(
            'panel detail has measurements without numeric values'
        )
    if uncounted_pattern:
        review_reasons.append(
            'part drawing shows the hole size without a count; confirm how many holes it needs'
        )
    if missing_measurements and invalid_part:
        review_reasons.append(
            'part has incomplete measurements that may satisfy missing requirements'
        )
    if any(
        not item.get('verified', False) and not accepted_annotation(item)
        for item in detail.get('measurements', [])
    ):
        review_reasons.append('panel detail has unverified measurements')
    unknown_units = any(
        item.get('unit') is None for item in detail.get('measurements', [])
    )
    if unknown_units:
        review_reasons.append('drawing measurement units are unspecified')
    if any(
        item.get('status') == 'REVIEW' and not accepted_annotation(item)
        for item in detail.get('thread_callouts', [])
    ):
        review_reasons.append('panel thread callouts require review')
    verified_items = [
        item
        for item in part_items
        if item.get('verified', False) or accepted_annotation(item)
    ]
    verified_part = _fit_to_panel(
        detail.get('measurements', []),
        verified_items,
        _measurement_counter(verified_items)[0],
        repeated_callouts=is_pdf,
    )
    # Holes beside a labelled cutout are not part of the cutout comparison;
    # unless this part accounts for them, the result cannot be a clean PASS.
    side_holes = [
        item
        for item in [
            *context_requirements.get('measurements', []),
            *(
                item for item in layout_requirements
                if item.get('section') == 'measurements'
            ),
        ]
        if item.get('category') == 'diameter'
    ]
    unchecked_holes = any(
        not any(part_fits_panel(part_item, hole) for part_item in part_items)
        for hole in side_holes
    )
    if unchecked_holes:
        review_reasons.append(
            'panel holes beside the cutout are not checked against this part'
        )
    counts_differ = _hole_counts_differ(
        [
            *(
                item
                for item in detail.get('measurements', [])
                if item.get('category') == 'diameter'
            ),
            *side_holes,
        ],
        [item for item in part_items if item.get('category') == 'diameter'],
        repeated_callouts=is_pdf,
    )
    if counts_differ:
        review_reasons.append(
            'hole counts differ between the panel and the part drawing'
        )
    lengths_repeated = is_pdf and _lengths_repeated(
        detail.get('measurements', []), part_items, matched_measurements
    )
    if lengths_repeated:
        review_reasons.append(
            'equal panel sizes are matched by separate PDF readings, which may be one dimension printed twice; confirm on the drawing, then set the quantity in the PDF review'
        )
    # Without a CUTOUT label the opening's own size looks like panel spacing,
    # so sizes set aside here must be shown unless this part has them too.
    # The same goes for the other side of a cutout with one labelled side.
    uncompared_sizes = []
    one_side = (
        bool(cutout_items)
        and all(
            item.get('category') in {'linear', 'aligned'} for item in cutout_items
        )
        and sum(_measurement_counter(cutout_items)[0].values()) == 1
    )
    if one_side or (
        comparison_scope == 'cutout_diameter' and not cutout_items
    ):
        # A note repeating a measurement (same handle) is already counted.
        measured = {
            item.get('source', {}).get('handle')
            for item in panel_detail.get('measurements', [])
        } - {None}
        def as_length(item):  # an aligned dimension is a slanted linear one
            aligned = item.get('category') == 'aligned'
            return dict(item, category='linear') if aligned else item

        def may_be_side(item):  # unlike an angle, a corner radius or a hole
            return not str(item.get('category')).startswith(
                ('ang', 'radius', 'diameter')
            )

        part_sizes = [as_length(item) for item in part_items]
        if one_side:
            part_sizes = [
                as_length(item)
                for item in mark_stacked_minus_zero(
                    whole_part.get('measurements', []), readings
                )
                if not non_mounting_feature(item)
            ]
            set_aside = [
                as_length(item)
                for item in panel_detail.get('measurements', [])
                if not is_cutout(item) and may_be_side(item)
            ]
        else:
            set_aside = [
                as_length(item)
                for item in layout_requirements
                if item.get('section') == 'measurements'
                and item.get('category') != 'diameter'
            ] + [
                dict(item, category='radius')  # the only hole note set aside
                for item in layout_requirements
                if item.get('section') == 'hole_callouts'
                and item.get('source', {}).get('handle') not in measured
            ]
        needed, unusable = _measurement_counter(set_aside)
        found = needed & _fit_to_panel(
            set_aside, part_sizes, _measurement_counter(part_sizes)[0],
            repeated_callouts=is_pdf,
        )
        if unusable or needed - found or (
            is_pdf and _lengths_repeated(set_aside, part_sizes, found)
        ):
            uncompared_sizes = set_aside
        # A size that could not be read cannot be ruled out as the opening.
        uncompared_sizes = uncompared_sizes + [
            item for item in not_compared(panel_detail)
            if not one_side or may_be_side(item)
        ]
    uncompared_reason = (
        'panel sizes without a CUTOUT label were not matched to this part: '
        + ', '.join(
            str(item.get('display_value') or item.get('value') or 'unreadable size')
            for item in uncompared_sizes
        )
        + '; check whether they are the opening or only spacing'
    )
    if uncompared_sizes:
        review_reasons.append(uncompared_reason)
    for key, count in consumed_cutout_lines.items():
        verified_part[key] -= count
        if not verified_part[key]:
            del verified_part[key]
        verified_part[('diameter', key[1], key[2])] += count
    if matched_measurements - verified_part:
        review_reasons.append('matching part measurements require review')
    if is_pdf:
        if any(m.get('requires_source_confirmation') for m in part_items):
            review_reasons.append(
                'An accepted PDF value is shown as a match but still needs source confirmation'
            )
        if any(c.get('requires_source_confirmation') for c in pdf_candidates):
            review_reasons.append(
                'Edited PDF evidence needs source confirmation before it can match'
            )
        if not part.get('coverage_confirmed'):
            review_reasons.append(
                'PDF part page coverage and applicability require review'
            )
        if any(
            t.get('status') != 'RESOLVED'
            for t in part.get('thread_callouts', [])
        ):
            review_reasons.append('PDF part thread callouts require review')
        if (
            pdf_candidates
            and not part.get('measurements')
            and not part.get('thread_callouts')
        ):
            review_reasons.append(
                'This is an unreviewed PDF extraction: review it, then add the downloaded decisions with Add Part Drawings'
            )
        if pending_measurements or pending_threads:
            review_reasons.append(
                'Possible PDF matches are listed under Pending Review; they are not approved matches'
            )
        if glyph_leads_used:
            review_reasons.append(
                'A PDF length without a diameter symbol is listed as a possible hole size; confirm it on the drawing'
            )
    status = (
        'REVIEW'
        if review_reasons
        else ('PASS' if measurements_match and threads_match else 'FAIL')
    )
    # Displayed-value PASS answers whether the extracted requirements are
    # satisfied. Document/geometry quality is reported separately.
    # A tapped-hole callout with no readable count is an unknown requirement.
    unread_thread_counts = any(
        item.get('quantity_unresolved')
        for item in detail.get('thread_callouts', [])
    )
    requirement_review = [
        reason
        for reason in review_reasons
        if reason
        not in {
            'PDF part page coverage and applicability require review',
            uncompared_reason,
        }
    ]
    requirements_satisfied = (
        bool(panel_measurements or panel_threads)
        and measurements_match
        and threads_match
        and not invalid_panel
        and not invalid_panel_threads
        and (comparison_mode == 'displayed_values' or not requirement_review)
        and not unchecked_holes
        and not counts_differ
        and not lengths_repeated
        and not unchecked_callouts
        and not unread_dimensions
        and not unread_thread_counts
        and not unknown
    )
    # A match that needs a size nobody identified (a body or bezel size may
    # equal the opening) is shown, but sent to review.
    unidentified_sizes = []
    values = whole_part.get('measurements', [])
    identified = [m for m in values if not _unidentified_size(m)]
    if requirements_satisfied and len(identified) < len(values):
        # A part that labels its own cutout, at a size this panel does not
        # have, is not rescued by an unlabelled number that happens to fit.
        # Without a CUTOUT label on the panel, a single round hole may be the
        # opening; a pattern of holes is for mounting.
        openings = cutout_items or [
            item for item in detail.get('measurements', [])
            if item.get('category') == 'diameter' and item.get('quantity', 1) == 1
        ]
        sizes = [
            item for item in panel_detail.get('measurements', [])
            if not cutout_items or is_cutout(item)
            or item.get('category') == 'diameter'
        ]
        # A label on a scanned part of the page is not used to match, but it
        # still says that another number is not the cutout.
        scanned = [
            m for m in whole_part.get('unresolved_dimensions', [])
            if str(m.get('source', {}).get('extraction', '')).startswith('ocr')
            and not m.get('conflicting_text')
            and not m.get('parse_incomplete')
            and review_decisions.get(m.get('id'), {}).get('action') != 'reject'
        ]
        other_cutouts = [
            m for m in [*identified, *scanned]
            if is_cutout(m) and m.get('category') in {'linear', 'diameter'}
            and part_range_mm(m) is not None
            # The label may lack the diameter sign, so any kind of size counts.
            and not any(
                part_fits_panel(dict(m, category=item.get('category')), item)
                for item in sizes
            )
        ]
        chance = [
            m for m in values
            if other_cutouts and _unidentified_size(m)
            and any(part_fits_panel(m, item) for item in openings)
            # A scanned cutout label at this same size speaks for it.
            and not any(
                is_cutout(c)
                and (c.get('value'), c.get('unit')) == (m['value'], m.get('unit'))
                for c in scanned
            )
        ]

        def shown(items):
            return ', '.join(
                dict.fromkeys(
                    str(m.get('display_value') or m['value']) for m in items
                )
            )

        if chance:
            result = compare_detail_to_part(
                panel,
                dict(whole_part, measurements=[m for m in values if m not in chance]),
                detail_name,
                comparison_mode=comparison_mode,
                comparison_scope=comparison_scope,
            )
            if not result['requirements_satisfied']:
                result['review_reasons'].append(
                    f'the part labels its cutout {shown(other_cutouts)}, which does '
                    f'not fit; {shown(chance)} fits but is not labelled as the '
                    'cutout, so it was not used. If it is the cutout, approve it '
                    'in the PDF review or Manual Correction'
                )
                result['quality_status'] = 'REVIEW'
                if result['status'] == 'FAIL':
                    result['status'] = 'REVIEW'
                return result
        without = compare_detail_to_part(
            panel,
            dict(whole_part, measurements=identified),
            detail_name,
            comparison_mode=comparison_mode,
            comparison_scope=comparison_scope,
        )
        # Also when only they could account for an unlabelled opening.
        if not without['requirements_satisfied'] or (
            without['uncompared_sizes'] and not uncompared_sizes
        ):
            unidentified_sizes = without['uncompared_sizes'] or [
                *detail.get('measurements', []),
                *detail.get('hole_callouts', []),
            ]
            uncompared_sizes = uncompared_sizes + unidentified_sizes
            used = [
                m for m in values
                if _unidentified_size(m)
                and any(
                    part_fits_panel(m, item)
                    for item in panel_detail.get('measurements', [])
                )
            ]
            review_reasons.append(
                'the matching PDF sizes are not identified as the cutout or hole'
                + (f' ({shown(used)})' if used else '') + '; '
                'confirm them on the drawing, then approve them in the PDF review or Manual Correction'
            )
            status = 'REVIEW'
    if comparison_mode == 'displayed_values' and requirements_satisfied:
        status = 'REVIEW' if uncompared_sizes else 'PASS'
    elif comparison_mode == 'displayed_values' and (
        missing_measurements or missing_threads
    ):
        status = (
            'REVIEW'
            if matched_measurements
            or matched_threads
            or pending_measurements
            or pending_threads
            else 'MISSING'
        )
    if (
        comparison_scope == 'cutout_diameter'
        and layout_requirements
        and not unknown
        and not any(
            detail.get(section)
            for section in (
                'measurements',
                'hole_callouts',
                'thread_callouts',
                'unresolved_dimensions',
                'invalid_measurements',
                'unverified_measurements',
            )
        )
    ):
        status = 'NOT_APPLICABLE'
    pending_rows = {
        'measurements': _difference(
            pending_measurements,
            Counter(),
            detail.get('measurements', []),
            numeric_candidates,
        ),
        'threads': _difference(
            pending_threads, Counter(), evidence_items=thread_candidates
        ),
    }
    relevant_pdf_candidates = list(
        {
            item.get('id', id(item)): item
            for section in pending_rows.values()
            for row in section
            for item in row.get('candidates', [])
        }.values()
    )
    missing_rows = _difference(
        missing_measurements,
        pending_measurements,
        detail.get('measurements', []),
    )
    if is_pdf and not requirements_satisfied:
        # The size may be on the drawing, in text that could not be read.
        missing_values = [row['display_key'][1] for row in missing_rows]
        unclear = dict.fromkeys(
            str(m['display_value'])
            for m in whole_part.get('unresolved_dimensions', [])
            if m.get('parse_incomplete') and m.get('display_value')
            and review_decisions.get(m.get('id'), {}).get('action') != 'reject'
            and any(
                abs(numeric(number) - value) < 0.0005
                for number in re.findall(NUMBER, str(m['display_value']))
                if not re.search(r'/0+$', number)  # wire size 2/0
                for value in missing_values
            )
        )
        if unclear:
            review_reasons.append(
                f"unclear text {', '.join(unclear)} may hold a missing size; "
                'if it does, enter it in the PDF review or Manual Correction'
            )
    return {
        'schema_version': 1,
        'detail': detail_name,
        'part_number': part['part_number'],
        'association_status': 'UNCONFIRMED',
        'status': status,
        'requirements_satisfied': requirements_satisfied,
        'quality_status': 'REVIEW' if review_reasons else 'CLEAR',
        'comparison_mode': comparison_mode,
        'requirement_scope': comparison_scope
        if comparison_scope != 'all'
        else 'cutout'
        if cutout_items
        else 'all',
        'layout_requirements': layout_requirements,
        'uncompared_sizes': uncompared_sizes,
        'unidentified_sizes': unidentified_sizes,
        'context_requirements': context_requirements,
        'display_units': 'source_drawing',
        'normalized_length_unit': 'mm',
        'geometry_verified': comparison_mode == 'verified'
        and status == 'PASS'
        and part.get('source', {}).get('format') != 'PDF',
        'notes': (
            ['Compares displayed requirements; does not verify CAD geometry.']
            + (
                [
                    'A source-confirmed PDF cutout measurement matched a diameter requirement where the extracted text omitted the diameter symbol.'
                ]
                if consumed_cutout_lines
                else []
            )
            + (
                [
                    'Units are unspecified on both inputs; only drawing numbers are compared.'
                ]
                if unknown_units
                else []
            )
            if comparison_mode == 'displayed_values'
            else []
        )
        + [
            'Values are shown in their source drawing units; compatible lengths are converted internally for matching.'
        ]
        + (
            [
                'PASS means all compared cutouts and holes are matched; sizes in Panel Layout are not part of it.'
                if comparison_scope == 'cutout_diameter'
                else 'PASS means all panel values and quantities are matched and none was left unread; other extraction and ownership review notes are reported separately.'
            ]
            if comparison_mode == 'displayed_values'
            else []
        )
        + (
            [
                'Comparing CUTOUT dimensions only; other detail dimensions are retained as context.'
            ]
            if cutout_items and comparison_scope == 'all'
            else []
        )
        + (
            [
                'Comparing cutouts and diameters; spacing requires matching feature labels in the reference.'
            ]
            if comparison_scope == 'cutout_diameter'
            else []
        ),
        'measurements_match': measurements_match,
        'threads_match': threads_match,
        'matched': {
            'measurements': _difference(
                matched_measurements, Counter(), detail.get('measurements', [])
            ),
            'threads': _difference(matched_threads, Counter()),
        },
        'missing_from_part': {
            'measurements': missing_rows,
            'threads': _difference(missing_threads, pending_threads),
        },
        'pending_review': pending_rows,
        'extra_in_part': {
            'measurements': _difference(
                part_measurements - consumed_cutout_lines,
                panel_measurements,
                part.get('measurements', []),
            ),
            'threads': _difference(part_threads, panel_threads),
        },
        'review_reasons': review_reasons,
        'invalid_measurements': {'panel': invalid_panel, 'part': invalid_part},
        'invalid_threads': {
            'panel': invalid_panel_threads,
            'part': invalid_part_threads,
        },
        'part_quality': {
            'unresolved': part.get('unresolved_dimensions', []),
            'relevant_unresolved': relevant_pdf_candidates,
        },
        'panel_quality': {
            'invalid': detail.get('invalid_measurements', []),
            'unverified': unverified,
            'unresolved': detail.get('unresolved_dimensions', []),
        },
    }


def summarize_detail_matches(reports, *, requirements_satisfied=None):
    """Summarize one detail across all candidate files without pooling evidence."""
    reports = list(reports)
    satisfied = (
        any(report['status'] == 'PASS' for report in reports)
        if requirements_satisfied is None
        else requirements_satisfied
    )
    if satisfied:
        return 'PASS'
    if any(
        row.get('count', 0) > 0
        for report in reports
        for rows in report.get('matched', {}).values()
        for row in rows
    ):
        return 'REVIEW'
    if any(report['status'] == 'MISSING' for report in reports):
        return 'MISSING'
    if reports and all(
        report['status'] == 'NOT_APPLICABLE' for report in reports
    ):
        return 'NOT_APPLICABLE'
    return 'REVIEW'


def compare_all_details(
    panel, part, *, comparison_mode='verified', comparison_scope='all'
):
    if not panel.get('details'):
        raise ValueError('Panel input contains no details')
    results = {
        name: compare_detail_to_part(
            panel,
            part,
            name,
            comparison_mode=comparison_mode,
            comparison_scope=comparison_scope,
        )
        for name in panel['details']
    }
    matching = [
        name for name, result in results.items() if result['status'] == 'PASS'
    ]
    return {
        'schema_version': 1,
        'part_number': part.get('part_number'),
        'comparison_mode': comparison_mode,
        'status': 'PASS'
        if matching
        else (
            'REVIEW'
            if any(result['status'] == 'REVIEW' for result in results.values())
            else 'MISSING'
            if any(result['status'] == 'MISSING' for result in results.values())
            else 'NOT_APPLICABLE'
            if all(
                result['status'] == 'NOT_APPLICABLE'
                for result in results.values()
            )
            else 'FAIL'
        ),
        'matching_details': matching,
        'results': results,
    }
