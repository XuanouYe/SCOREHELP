"""Reviewed form functions above musical-content phrases, shared by both videos.

Validation checks the declared contract, not the truth of a musical analysis.
Tempo directions may corroborate a boundary; they cannot name either level alone.
"""
from fractions import Fraction
import math
import re


def position(value):
    return float(Fraction(*value) if isinstance(value, (list, tuple)) else Fraction(str(value)))


def validate_label(label, role):
    if (not isinstance(label, str) or not label.strip() or '\n' in label
            or any(word in label for word in ('审查草稿', '预览版', '待审核', '待完成'))):
        raise ValueError(f'{role}: navigation requires actual musical labels')
    # Remove only a trailing measure locator before detecting tempo-only names.
    text = re.sub(r'[（(]\s*(?:mm?\.?\s*)?\d+\s*[–—至-]\s*\d+\s*[）)]\s*$', '', label).strip()
    tempo = r'(?:(?:poco|meno|pi[uù]|molto|non|troppo|ma|ben)\s+)*(?:allegro|allegretto|andante|andantino|adagio|largo|larghetto|lento|presto|prestissimo|vivace|moderato)(?:\s+\w+)*|tempo\s*(?:i+|1|primo)|a\s+tempo|ma\s+ben\s+marc\.?|原速|恢复原速|稍慢|稍快|快板|慢板|行板'
    if re.fullmatch(tempo, text, re.IGNORECASE):
        raise ValueError(f'{role}: tempo-only labels cannot replace form function or musical content')


def validate_structure(data, total):
    if not isinstance(data, dict) or data.get('reviewed') is not True:
        raise ValueError('Structure must be musically reviewed before rendering')
    if not isinstance(data.get('basis'), str) or not data['basis'].strip():
        raise ValueError('Structure needs musical evidence in basis: themes, phrases and harmonic/formal function')

    def check(rows, start, end, role, parent_label=None):
        if not isinstance(rows, list) or not rows:
            raise ValueError('Both structural navigation levels require full coverage')
        cursor = start
        for row in rows:
            validate_label(row.get('label'), role)
            if 'short_label' in row:
                validate_label(row['short_label'], role)
            if role == 'content' and row['label'].strip() == parent_label.strip():
                raise ValueError('Musical content must describe the material, not repeat its form function')
            if 'repeat_pass' in row and (role != 'content' or row['repeat_pass'] not in ('first', 'repeat')):
                raise ValueError('Repeat pass belongs to musical content and must be first or repeat')
            a, b = position(row['start_q']), position(row['end_q'])
            if not math.isfinite(a + b) or abs(a - cursor) > 1e-6 or b <= a:
                raise ValueError('Structural segments must be ordered, contiguous and positive')
            if role == 'function':
                check(row.get('children'), a, b, 'content', row['label'])
            cursor = b
        if abs(cursor - end) > 1e-6:
            raise ValueError('Structural segments must cover full score extent')

    check(data.get('sections'), 0., position(total), 'function')
    if 'cohort_sections' in data:
        cursor = 0.
        for row in data['cohort_sections']:
            a, b = position(row['start_q']), position(row['end_q'])
            if not math.isfinite(a + b) or abs(a - cursor) > 1e-6 or b <= a:
                raise ValueError('cohort_sections must be ordered, contiguous and positive')
            cursor = b
        if abs(cursor - position(total)) > 1e-6:
            raise ValueError('cohort_sections must cover full score extent')
