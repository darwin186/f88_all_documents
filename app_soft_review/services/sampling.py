"""Reproducible sampling; this module is independent of database iteration order."""
import random
from collections import defaultdict
from fractions import Fraction


def choose_sample(rows, size, cap, seed, checked_shops=()):
    if size < 1 or cap < 1:
        raise ValueError("Cỡ mẫu và trần xe máy phải lớn hơn 0.")
    rng = random.Random(str(seed))
    rows = sorted(rows, key=lambda row: row["id"])
    cars = [row for row in rows if row["asset_type"] == "car"]
    groups = defaultdict(list)
    for row in rows:
        if row["asset_type"] == "motorbike":
            groups[row["shop_id"]].append(row)
    need = max(0, size - len(cars))
    car_shops = {row["shop_id"] for row in cars}
    checked_shops = set(checked_shops)
    shops = sorted(groups)
    rng.shuffle(shops)
    shops.sort(key=lambda shop: 2 if shop in car_shops else (1 if shop in checked_shops else 0))
    quotas = {shop: 0 for shop in shops}
    method = "one_per_shop" if len(shops) >= need else "proportional"
    fractions = {}
    if method == "one_per_shop":
        for shop in shops[:need]:
            quotas[shop] = 1
    elif shops:
        total = sum(map(len, groups.values()))
        for shop in shops:
            exact = Fraction(need * len(groups[shop]), total)
            fractions[shop] = exact - int(exact)
            rounded = (2 * exact.numerator + exact.denominator) // (2 * exact.denominator)
            quotas[shop] = min(len(groups[shop]), cap, max(1, rounded))
        target = min(need, sum(min(cap, len(groups[shop])) for shop in shops))
        # Adjust one per shop per pass; retain seeded order for equal remainders.
        while sum(quotas.values()) != target:
            adding = sum(quotas.values()) < target
            eligible = [shop for shop in shops if quotas[shop] < min(cap, len(groups[shop]))] if adding else [shop for shop in shops if quotas[shop] > 1]
            if not eligible:
                break
            eligible.sort(key=lambda shop: fractions[shop], reverse=adding)
            for shop in eligible:
                if sum(quotas.values()) == target:
                    break
                quotas[shop] += 1 if adding else -1
    selected = [row["id"] for row in cars]
    for shop in shops:
        selected.extend(row["id"] for row in rng.sample(groups[shop], quotas[shop]))
    warnings = []
    if len(cars) > size:
        warnings.append("Số ô tô vượt cỡ mẫu; vẫn lấy toàn bộ ô tô.")
    if len(selected) < size:
        warnings.append(f"Thiếu {size - len(selected)} hợp đồng so với cỡ mẫu do pool hoặc trần xe máy.")
    other_count = sum(row["asset_type"] == "other" for row in rows)
    if other_count:
        warnings.append(f"Có {other_count} hợp đồng loại tài sản khác, cần rà soát hoặc thêm tay.")
    return {"ids": sorted(selected), "car_count": len(cars), "motorbike_count": len(selected) - len(cars),
            "pool_count": len(rows), "method": method, "quotas": {str(k): v for k, v in quotas.items()},
            "needed_motorbikes": need, "warnings": warnings}
