"""Duration summaries using nearest-rank percentiles."""
import math


def summarize(values):
    ordered = sorted(values)
    if not ordered:
        return None
    return {'samples': len(ordered), 'p50_ms': round(ordered[math.ceil(len(ordered)*.5)-1], 2),
            'p95_ms': round(ordered[math.ceil(len(ordered)*.95)-1], 2),
            'max_ms': round(ordered[-1], 2), 'mean_ms': round(sum(ordered)/len(ordered), 2)}
