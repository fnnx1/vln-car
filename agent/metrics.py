"""DeepSeek Flash usage. Unknown counters stay null, including in totals."""
FIELDS = ("prompt_tokens", "completion_tokens", "prompt_cache_hit_tokens",
          "prompt_cache_miss_tokens")


def summarize(calls):
    totals = {}
    for name in FIELDS:
        values = [(c["usage"] or {}).get(name) for c in calls]
        totals[name] = sum(values) if values and all(
            type(n) is int and n >= 0 for n in values) else None
    prompt, output, hit, miss = (totals[k] for k in FIELDS)
    totals["total_tokens"] = None if None in (prompt, output) else prompt + output
    totals["cache_hit_percent"] = None
    totals["estimated_usd_range"] = None
    if None not in (hit, miss):
        if hit + miss:
            totals["cache_hit_percent"] = round(100 * hit / (hit + miss), 4)
        if output is not None:
            # USD per million tokens, https://api-docs.deepseek.com/quick_start/pricing/
            nano_usd = 3 * hit + 150 * miss + 600 * output
            totals["estimated_usd_range"] = [nano_usd / 1e9, 2 * nano_usd / 1e9]
    return dict(totals, calls=len(calls), images=sum(c["images"] for c in calls),
                elapsed_ms=round(sum(c["elapsed_ms"] for c in calls), 2))
