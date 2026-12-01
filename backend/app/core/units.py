from decimal import Decimal


def volume_m3(
    width: Decimal | float,
    length: Decimal | float,
    height: Decimal | float
) -> Decimal:
    width_m: Decimal = Decimal(str(width))
    length_m: Decimal = Decimal(str(length))
    height_m: Decimal = Decimal(str(height))
    
    volume: Decimal = width_m * length_m * height_m
    return volume


def percent(
    used: Decimal | float,
    total: Decimal | float
) -> float:
    total_decimal: Decimal = Decimal(str(total))
    if total_decimal <= 0:
        return 0.0
    
    used_decimal: Decimal = Decimal(str(used))
    ratio: Decimal = used_decimal / total_decimal
    percentage: Decimal = ratio * Decimal(100)
    
    return round(float(percentage), 1)
