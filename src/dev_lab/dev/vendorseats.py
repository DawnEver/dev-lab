"""SOFTWARE SEATS LIVE UNDER ``[dev.vendors.<v>]`` (D243): their render rows, and the refusal of any other spelling.

A vendor's ``seats`` and each sub-feature's (``[dev.vendors.<vendor>.<name>]``, a table under the vendor) render as
the machine file's ``[capabilities.<name>]`` (:func:`seat_rows`); a host file's own ``[capabilities.<name>] seats``
(a development host's or, D249, an HPC account's) is refused naming the move, with no compatibility path
(:func:`capability_seat_refusals`).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final, cast

#: What a ``[capabilities.<name>]`` row carries beside its ``seats``, when declared: what holds a seat, and the most
#: of it one job may run at once (:mod:`lab_commons.box.machine`).
_CARRIED: Final = ('in_use', 'max_parallel')

__all__ = ['capability_seat_refusals', 'features_of', 'seat_rows']


def features_of(vendor: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    """*vendor*'s sub-features (``[dev.vendors.<vendor>.<name>]``): each of its tables but ``in_use``."""
    return {
        key: cast('Mapping[str, Any]', value)
        for key, value in vendor.items()
        if isinstance(value, Mapping) and key != 'in_use'
    }


def seat_rows(vendors: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """The ``[capabilities.<name>]`` rows *vendors* render: each vendor and sub-feature with ``seats > 0`` (D243).

    A row carries ``seats`` and each declared one of :data:`_CARRIED`; a sub-feature (a table under the vendor) is named
    alone.
    """
    rows: dict[str, dict[str, Any]] = {}
    for name, vendor in vendors.items():
        if not isinstance(vendor, Mapping):
            continue
        table = cast('Mapping[str, Any]', vendor)
        for row_name, row in {name: table, **features_of(table)}.items():
            if row.get('seats'):
                rows[row_name] = {'seats': row['seats']} | {key: row[key] for key in _CARRIED if key in row}
    return rows


def capability_seat_refusals(host: Mapping[str, Any]) -> list[str]:
    """Each ``[capabilities.<name>] seats`` of a host file, refused with its move (D243, D249, no compatibility).

    A software seat lives under ``[dev.vendors.<vendor>]`` (a sub-feature as ``[dev.vendors.<vendor>.<name>]``); the
    render writes its ``[capabilities.<name>]`` row. A capability without seats (a marker) is not a seat.
    """
    held: object = host.get('capabilities')
    table: Mapping[str, object] = cast('Mapping[str, object]', held) if isinstance(held, Mapping) else {}
    return [
        f'[capabilities.{name}] seats is a software seat read from [dev.vendors.<vendor>] only (D243, D249, no '
        f'compatibility path).\nDoor: move it to [dev.vendors.{name}] seats, or to its vendor sub-feature '
        f'[dev.vendors.<vendor>.{name}] seats (with its in_use), and drop the [capabilities.{name}] table'
        for name, row in table.items()
        if isinstance(row, Mapping) and 'seats' in row
    ]


# a new capability, superseding nothing (O54, D87)
__provenance__ = ('original',)
