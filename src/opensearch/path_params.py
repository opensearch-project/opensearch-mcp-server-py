# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

from typing import Any
from urllib.parse import quote


def quote_path_param(value: Any) -> str:
    """Percent-encode a path parameter as one segment.

    ',', '*' and ':' stay as they are, for index lists, wildcards and cluster:index.
    The memory tools encode with safe='' instead on purpose: memory IDs need none of
    these characters kept. Do not unify the two.
    """
    text = str(value)
    if text in ('.', '..'):
        raise ValueError(f'Invalid path parameter value: {text!r}')
    return quote(text, safe=',*:')
