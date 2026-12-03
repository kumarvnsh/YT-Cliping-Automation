"""Read Shotsnip's growth-lab state (written by the Studio dashboard's growth lab in D:\\YT-Automation).

The lab runs title-and-hook style split tests on alternate Shorts and moves the search-group mix one step at a
time toward what earns views (owner, 3 Dec 2026: automatic within limits). This module only reads its file;
every function returns a safe default when the file is missing or broken, so clipping never stops because of it.
"""
from pathlib import Path
import json
import os

FILE = Path(os.environ.get('HISTOLD_HOME', r'D:\histold')) / 'control' / 'growth' / 'shotsnip.json'
GROUPS = ('animals', 'kids', 'fails')
FORBIDDEN_CHARS = 300


def _load(path=None):
    try:
        data = json.loads(Path(path or FILE).read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _style(data):
    style = data.get('style')
    return style if isinstance(style, dict) else {}


def assign(made_counts, path=None):
    """{'test', 'arm'} for the next Short, or None. made_counts maps test id -> Shorts already given an arm."""
    test = _style(_load(path)).get('active')
    if not isinstance(test, dict) or not test.get('id'):
        return None
    made = int((made_counts or {}).get(test['id'], 0))
    if made >= int(test.get('posts') or 16):
        return None
    return {'test': test['id'], 'arm': 'variant' if made % 2 == 0 else 'control'}


def prompt_note(growth, path=None):
    """Learned style lines for every Short, plus the instruction under test for variant Shorts."""
    style = _style(_load(path))
    lines = [str(item.get('instruction'))[:FORBIDDEN_CHARS] for item in style.get('learned') or []
             if isinstance(item, dict) and item.get('instruction')]
    if growth and growth.get('arm') == 'variant':
        for test in [style.get('active')] + list(style.get('measuring') or []):
            if isinstance(test, dict) and test.get('id') == growth.get('test') and test.get('instruction'):
                lines.append(str(test['instruction'])[:FORBIDDEN_CHARS])
    if not lines:
        return ''
    return ('\nStyle guidance learned from this audience (style only; the title rules above still apply, '
            'and titles stay broad):\n- ' + '\n- '.join(lines) + '\n')


def weights(path=None):
    """The lab's search-group weights, or None. Every group keeps a weight of at least 1."""
    value = (_load(path).get('mix') or {}).get('weights')
    if not isinstance(value, dict):
        return None
    out = {g: int(w) for g, w in value.items() if g in GROUPS and isinstance(w, int) and 1 <= w <= 3}
    return out if len(out) >= 2 else None
